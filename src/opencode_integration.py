"""Cross-platform OpenCode plugin configuration integration helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from ouc_common import opencode_config_candidates

_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _strip_jsonc(text: str) -> str:
    """Strip JSONC comments outside strings and trailing commas before closing brackets."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                i += 2
                while i < n and text[i] not in "\r\n":
                    i += 1
                continue
            if nxt == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i = min(n, i + 2)
                continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    return _TRAILING_COMMA_RE.sub(r"\1", cleaned)


def _load_config(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8-sig")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = json.loads(_strip_jsonc(raw))
    if not isinstance(data, dict):
        raise ValueError("OpenCode config root must be a JSON object")
    return data


def _choose_config_path(config_path: Path | str | None) -> Path:
    if config_path is not None:
        return Path(config_path)
    candidates = opencode_config_candidates()
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def _plugin_key(plugin_path: Path | str) -> str:
    return str(Path(plugin_path))


def _backup_config(path: Path) -> None:
    if path.is_file():
        backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, backup)


def _write_config(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def upsert_opencode_plugin(
    plugin_path: Path | str,
    config_path: Path | str | None = None,
) -> tuple[bool, str, Path | None]:
    """Ensure plugin_path is present in OpenCode's `plugins` array."""
    path = _choose_config_path(config_path)
    try:
        data = _load_config(path) if path.is_file() else {}
    except Exception as exc:
        return False, f"could not parse OpenCode config {path}: {exc}", path
    plugins = data.get("plugins")
    if plugins is None:
        plugins = []
    if not isinstance(plugins, list):
        return False, f"OpenCode config `plugins` is not a list in {path}", path
    key = _plugin_key(plugin_path)
    if any(str(item) == key for item in plugins):
        return True, "already configured", path
    plugins.append(key)
    data["plugins"] = plugins
    try:
        _backup_config(path)
        _write_config(path, data)
    except Exception as exc:
        return False, f"failed updating OpenCode config {path}: {exc}", path
    return True, f"configured in {path}", path


def remove_opencode_plugin(
    plugin_path: Path | str,
    config_path: Path | str | None = None,
) -> tuple[bool, str]:
    """Remove only our plugin entry from OpenCode config, keeping other plugins."""
    if config_path is not None:
        candidates = [Path(config_path)]
    else:
        candidates = [p for p in opencode_config_candidates() if p.is_file()]
    key = _plugin_key(plugin_path)
    changed_any = False
    errors: list[str] = []
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = _load_config(path)
        except Exception as exc:
            errors.append(f"{path}: {exc}")
            continue
        plugins = data.get("plugins")
        if not isinstance(plugins, list):
            continue
        kept = [item for item in plugins if str(item) != key]
        if len(kept) == len(plugins):
            continue
        data["plugins"] = kept
        try:
            _backup_config(path)
            _write_config(path, data)
            changed_any = True
        except Exception as exc:
            errors.append(f"{path}: {exc}")
    if errors and not changed_any:
        return False, "; ".join(errors)
    if changed_any:
        return True, "removed plugin entry"
    return True, "plugin entry not configured"
