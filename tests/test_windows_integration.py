"""Offline tests for Windows app integration invariants (no GUI required)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# avatar_ui imports psutil/webview at module import; tests run headless.
if "psutil" not in sys.modules:
    sys.modules["psutil"] = types.ModuleType("psutil")
if "webview" not in sys.modules:
    sys.modules["webview"] = types.ModuleType("webview")

import avatar_ui as au  # noqa: E402
import opencode_db as od  # noqa: E402
import ouc_common as oc  # noqa: E402


@contextlib.contextmanager
def _noop_lock(*args, **kwargs):
    yield


class WindowsIntegrationInvariantTests(unittest.TestCase):
    def test_worker_files_include_runtime_modules(self) -> None:
        self.assertIn("opencode_db.py", au._WORKER_FILES)
        self.assertIn("opencode_integration.py", au._WORKER_FILES)
        self.assertIn("auto_resume.py", au._WORKER_FILES)
        self.assertIn("zen_lane.py", au._WORKER_FILES)

    def test_clear_blacklist_never_deletes_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:10::"]}), encoding="utf-8"
            )
            api = object.__new__(au.AvatarControlApi)
            with mock.patch.object(au, "GUARD_STATE_FILE", state_file):
                res = api.clear_blacklist()
            self.assertTrue(res["ok"])
            self.assertIn("preserved", res["message"].lower())
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["blacklist"], ["2606:4700:10::"])

    def test_deep_reset_preserves_blacklist_and_uses_fresh_hop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:10::"], "hops": 7}),
                encoding="utf-8",
            )
            api = object.__new__(au.AvatarControlApi)
            api.set_edge_override = lambda edge: {"ok": True, "message": "ok"}
            api.repair_warp_connection = lambda: {"ok": True, "message": "ok"}
            api._clear_tor_exit_cache = lambda: None
            api._refresh_egress_async = lambda force=False: None
            api._last_tor_target = ""
            fake_hop = mock.Mock(return_value="2606:4700:20::1")
            with mock.patch.object(au, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(au, "LANE_DIR", Path(tmp) / "lane"), \
                 mock.patch.object(au, "clear_transient_opencode_caches", return_value=["cache"]), \
                 mock.patch.object(au, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(oc, "find_warp_cli", return_value="warp-cli"), \
                 mock.patch.object(au, "hop_fresh_once", fake_hop), \
                 mock.patch.object(au, "_clear_probe_cache", lambda: None), \
                 mock.patch.object(au, "state_file_lock", _noop_lock), \
                 mock.patch("opencode_db.strip_free_limit_errors", return_value={"cleared": 0, "deleted": 0}):
                res = api.deep_reset_identity()
            self.assertTrue(res["ok"])
            self.assertIn("blacklist preserved", res["message"])
            fake_hop.assert_called_once_with("warp-cli", max_reg_tries=5)
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["blacklist"], ["2606:4700:10::"])
            self.assertEqual(saved["hops_since_deep_reset"], 0)

    def test_window_title_reports_release_version(self) -> None:
        self.assertIn("2.5.0", au.WINDOW_TITLE)


class _TempDeploy:
    """Temporary layout with a fake bundle, plugin source, dest dirs and config."""

    def __init__(self, tmp: str) -> None:
        self.root = Path(tmp)
        self.bundle = self.root / "bundle"
        self.src = self.bundle / "src"
        self.plugin_src = self.bundle / "plugin"
        (self.plugin_src / "src").mkdir(parents=True)
        self.src.mkdir(parents=True)
        (self.src / "ouc_common.py").write_text("# stub\n", encoding="utf-8")
        (self.plugin_src / "package.json").write_text(
            json.dumps({"name": "opencode-unlimited-plugin", "version": "0.1.0"}),
            encoding="utf-8",
        )
        (self.plugin_src / "src" / "index.ts").write_text("export default 1\n", encoding="utf-8")
        self.dest = self.root / "dest"
        self.scripts = self.dest / "scripts"
        self.bin_dir = self.dest / "bin"
        self.lane = self.dest / "lane"
        self.config = self.root / "opencode.jsonc"

    def ensure(self) -> None:
        for path in (self.dest, self.scripts, self.bin_dir, self.lane):
            path.mkdir(parents=True, exist_ok=True)

    def patches(self, config_text: str | None = None):
        if config_text is not None:
            self.config.write_text(config_text, encoding="utf-8")
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(au, "_BUNDLE", self.src))
        stack.enter_context(mock.patch.object(au, "DEST_DIR", self.dest))
        stack.enter_context(mock.patch.object(au, "SCRIPTS_DIR", self.scripts))
        stack.enter_context(mock.patch.object(au, "BIN_DIR", self.bin_dir))
        stack.enter_context(mock.patch.object(au, "LANE_DIR", self.lane))
        stack.enter_context(mock.patch.object(au, "ensure_dirs", self.ensure))
        stack.enter_context(mock.patch.dict(os.environ, {"OPENCODE_CONFIG": str(self.config)}))
        return stack


class WindowsPluginDeployTests(unittest.TestCase):
    def test_deploy_installs_clear_wrapper_plugin_config_and_auto_resume_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _TempDeploy(tmp)
            fx.ensure()
            original = '{\n  "plugins": ["/existing/plugin"],\n  "model": "test/model"\n}\n'
            with fx.patches(original):
                res = au._deploy_scripts_and_shims()
            clear_wrapper = fx.bin_dir / "opencode-unlimited-clear.cmd"
            self.assertTrue(clear_wrapper.is_file())
            self.assertIn("--clear", clear_wrapper.read_text(encoding="ascii"))
            installed = fx.dest / "plugin"
            self.assertTrue((installed / "package.json").is_file())
            self.assertTrue((installed / "src" / "index.ts").is_file())
            saved = json.loads(fx.config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], ["/existing/plugin", str(installed)])
            self.assertEqual(saved["model"], "test/model")
            self.assertTrue((fx.root / "opencode.jsonc.bak").is_file())
            self.assertEqual((fx.lane / "auto_resume.flag").read_text(encoding="utf-8").strip(), "1")
            self.assertTrue(res.get("plugin_config_ok"), res)

    def test_deploy_preserves_disabled_auto_resume_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _TempDeploy(tmp)
            fx.ensure()
            (fx.lane / "auto_resume.flag").write_text("0\n", encoding="utf-8")
            with fx.patches('{"plugins": ["/existing"]}'):
                au._deploy_scripts_and_shims()
                au._deploy_scripts_and_shims()
            saved = json.loads(fx.config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], ["/existing", str(fx.dest / "plugin")])
            self.assertEqual((fx.lane / "auto_resume.flag").read_text(encoding="utf-8").strip(), "0")

    def test_run_cli_mode_clear_dispatches_to_opencode_db(self) -> None:
        summary = {"db": "x", "cleared": 2, "deleted": 1, "idle_reset": 0, "skipped": 0, "error": ""}
        out = io.StringIO()
        with mock.patch.object(au, "_attach_parent_console", lambda: None), \
             mock.patch.object(od, "strip_free_limit_errors", return_value=summary) as strip, \
             contextlib.redirect_stdout(out):
            rc = au._run_cli_mode(["--clear", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue()), summary)
        strip.assert_called_once_with(None, dry_run=True)

    def test_install_or_repair_deploys_plugin_config_and_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _TempDeploy(tmp)
            fx.ensure()
            api = object.__new__(au.AvatarControlApi)
            api._action_lock = threading.Lock()
            api._background = False
            api._egress_lock = threading.Lock()
            api._egress_v6 = ""
            api.toggle_autostart = mock.Mock(return_value={"ok": True})
            api.toggle_worker = mock.Mock(return_value={"ok": True})
            api.warp_connect = mock.Mock(return_value={"ok": True})
            api.toggle_desktop_service_proxy = mock.Mock(return_value={"ok": True})
            api._refresh_egress_async = mock.Mock()
            with fx.patches('{"plugins": ["/existing"]}'), \
                 mock.patch.object(au, "find_opencode_cli", return_value="opencode.exe"), \
                 mock.patch.object(au, "_ensure_warp_client_available", return_value=("warp-cli", "")), \
                 mock.patch.object(au, "_update_user_path", return_value=True), \
                 mock.patch.object(au, "_clear_probe_cache", lambda: None), \
                 mock.patch("proxy_chain.get_egress_config", return_value={"mode": "warp"}):
                res = api.install_or_repair()
            self.assertTrue(res["ok"], res)
            saved = json.loads(fx.config.read_text(encoding="utf-8"))
            self.assertIn(str(fx.dest / "plugin"), saved["plugins"])
            self.assertIn("/existing", saved["plugins"])
            self.assertEqual((fx.lane / "auto_resume.flag").read_text(encoding="utf-8").strip(), "1")
            self.assertTrue((fx.bin_dir / "opencode-unlimited-clear.cmd").is_file())

    def test_install_or_repair_still_deploys_shims_plugin_when_opencode_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _TempDeploy(tmp)
            fx.ensure()
            api = object.__new__(au.AvatarControlApi)
            api._action_lock = threading.Lock()
            api._background = False
            with fx.patches('{"plugins": ["/existing"]}'), \
                 mock.patch.object(au, "find_opencode_cli", return_value=None), \
                 mock.patch.object(au, "_update_user_path", return_value=True), \
                 mock.patch("proxy_chain.get_egress_config", return_value={"mode": "warp"}):
                res = api.install_or_repair()
            self.assertFalse(res["ok"])
            self.assertTrue((fx.bin_dir / "opencode.cmd").is_file())
            self.assertTrue((fx.bin_dir / "opencode-unlimited-clear.cmd").is_file())
            self.assertTrue((fx.dest / "plugin" / "package.json").is_file())
            saved = json.loads(fx.config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], ["/existing", str(fx.dest / "plugin")])
            self.assertEqual((fx.lane / "auto_resume.flag").read_text(encoding="utf-8").strip(), "1")

    def test_uninstall_removes_only_owned_plugin_entry_and_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _TempDeploy(tmp)
            fx.ensure()
            installed = fx.dest / "plugin"
            installed.mkdir(parents=True)
            (installed / "package.json").write_text("{}", encoding="utf-8")
            config_text = json.dumps(
                {"plugins": ["/other/plugin", str(installed)], "theme": "x"}
            )
            fx.config.write_text(config_text, encoding="utf-8")
            api = object.__new__(au.AvatarControlApi)
            api._action_lock = threading.Lock()
            api._egress_lock = threading.Lock()
            api._egress_v6 = ""
            api.toggle_autostart = mock.Mock(return_value={"ok": True})
            api.toggle_worker = mock.Mock(return_value={"ok": True})
            api.toggle_desktop_service_proxy = mock.Mock(return_value={"ok": True})
            with mock.patch.object(au, "DEST_DIR", fx.dest), \
                 mock.patch.object(au, "LANE_DIR", fx.lane), \
                 mock.patch.object(au, "_update_user_path", return_value=True), \
                 mock.patch.object(au, "is_killswitch_installed", return_value=False), \
                 mock.patch.object(au, "find_warp_cli", return_value=None), \
                 mock.patch.dict(os.environ, {"OPENCODE_CONFIG": str(fx.config)}):
                res = api.uninstall_all()
            self.assertTrue(res["ok"], res)
            saved = json.loads(fx.config.read_text(encoding="utf-8"))
            self.assertEqual(saved["plugins"], ["/other/plugin"])
            self.assertEqual(saved["theme"], "x")
            self.assertFalse(fx.dest.exists())


class ReleasePackagingTests(unittest.TestCase):
    def test_installer_metadata_version_and_repo_urls(self) -> None:
        iss = (ROOT / "installer" / "OpencodeUnlimited-Setup.iss").read_text(encoding="utf-8")
        self.assertIn("AppVersion=2.5.0", iss)
        self.assertIn("AppVerName=Opencode Unlimited 2.5.0", iss)
        self.assertIn("VersionInfoVersion=2.5.0.0", iss)
        self.assertIn(
            "AppPublisherURL=https://github.com/xclunderrated/openunlimited-private",
            iss,
        )
        self.assertIn(
            "AppSupportURL=https://github.com/xclunderrated/openunlimited-private/issues",
            iss,
        )
        self.assertIn(
            "AppUpdatesURL=https://github.com/xclunderrated/openunlimited-private/releases",
            iss,
        )
        self.assertNotRegex(iss, r"xclunderrated/openunlimited(?!-private)")
        self.assertNotIn("2.4.2", iss)

    def test_installer_skip_prereqs_gates_setup_but_keeps_system_integration(self) -> None:
        iss = (ROOT / "installer" / "OpencodeUnlimited-Setup.iss").read_text(encoding="utf-8")
        self.assertIn("function IsSkipPrereqs(): Boolean;", iss)
        self.assertIn("SkipPrereqs := IsSkipPrereqs();", iss)
        self.assertIn("SKIPPREREQS", iss)
        init_start = iss.index("procedure InitializeWizard;")
        init_end = iss.index("function ShouldSkipPage", init_start)
        init_body = iss[init_start:init_end]
        self.assertIn("if SkipPrereqs then", init_body)
        self.assertIn("CreatePrereqPage();", init_body)
        nxt_start = iss.index("function NextButtonClick")
        nxt_end = iss.index("// Post-install", nxt_start)
        nxt_body = iss[nxt_start:nxt_end]
        self.assertIn("if SkipPrereqs then", nxt_body)
        self.assertIn("wpReady", nxt_body)
        post_start = iss.index("if CurStep = ssPostInstall then")
        post_body = iss[post_start:]
        skip_idx = post_body.index("if SkipPrereqs then")
        run_idx = post_body.index("RunSystemIntegration();")
        self.assertLess(skip_idx, run_idx)
        between = post_body[skip_idx:run_idx]
        self.assertIn("InstallWarpFromTemp();", between)
        self.assertIn("InstallCliFromTemp();", between)

    def test_readme_documents_public_release_and_platform_chooser(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("https://github.com/xclunderrated/openunlimited-private", readme)
        self.assertIn("releases/latest/download/OpencodeUnlimited-Setup.exe", readme)
        self.assertIn("releases/latest/download/OpencodeUnlimited-Multi.exe", readme)
        self.assertNotRegex(readme, r"xclunderrated/openunlimited(?!-private)")
        self.assertNotIn("repository is private", readme.lower())
        self.assertIn("2.5.0", readme)
        self.assertIn("## Linux", readme)
        self.assertIn("## Windows", readme)
        self.assertIn("right sidebar", readme.lower())
        self.assertIn("10 seconds", readme.lower())
        self.assertIn("blacklist", readme.lower())
        self.assertNotIn("resets the /64 blacklist", readme)
        self.assertIn("plugin", readme.lower())

    def test_stale_binaries_are_removed_and_build_outputs_ignored(self) -> None:
        self.assertFalse((ROOT / "OpencodeUnlimited-Multi.exe").exists())
        self.assertFalse((ROOT / "installer" / "payload" / "OpencodeUnlimited-Multi.exe").exists())
        self.assertFalse((ROOT / "dist" / "OpencodeUnlimited-Setup.exe").exists())
        self.assertTrue((ROOT / "installer" / "payload" / ".gitkeep").exists())
        self.assertTrue((ROOT / "dist" / ".gitkeep").exists())
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("/OpencodeUnlimited-Multi.exe", ignore)
        self.assertIn("installer/payload/*", ignore)
        self.assertIn("!installer/payload/.gitkeep", ignore)
        self.assertIn("!dist/.gitkeep", ignore)
        self.assertIn("node_modules/", ignore)
        reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("2.5.0", reqs)
        self.assertNotIn("2.4.2", reqs)

    def test_github_actions_release_workflow_covers_tests_build_smoke_and_assets(self) -> None:
        workflow = ROOT / ".github" / "workflows" / "windows-release.yml"
        self.assertTrue(workflow.is_file())
        text = workflow.read_text(encoding="utf-8")
        self.assertFalse((ROOT / "docs" / "github-actions-build.yml").exists())
        self.assertNotRegex(text, r"xclunderrated/openunlimited(?!-private)")
        for expected in (
            "ubuntu-latest",
            "windows-latest",
            'python -m unittest discover -s tests -p "test_*.py"',
            "npm test",
            "npm run typecheck",
            "./build.ps1 -Installer",
            "/SKIPPREREQS=1",
            "/VERYSILENT",
            "unins",
            "gh release create",
            "gh release upload",
            "opencode-unlimited-linux.tar.gz",
            "OpencodeUnlimited-Setup.exe",
            "OpencodeUnlimited-Multi.exe",
            "refs/tags/v",
            "contents: write",
            "OPENCODE_CONFIG",
            "auto_resume.flag",
            "opencode-unlimited-clear.cmd",
            "Inno Setup 7",
            "-ISCC",
            "--clear",
            "--dry-run",
            "--json",
            "OPENCODE_DB",
        ):
            self.assertIn(expected, text)
        smoke_start = text.index("Smoke test bundled executable")
        smoke_end = text.index("Smoke test silent installer", smoke_start)
        smoke_body = text[smoke_start:smoke_end]
        self.assertNotIn("--lane", smoke_body)
        self.assertNotIn("--help", smoke_body)

    def test_build_script_rejects_legacy_inno_setup_6(self) -> None:
        build = (ROOT / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("Inno Setup 7", build)
        self.assertIn("function Test-InnoSetup7Compiler", build)
        self.assertIn("/?", build)
        self.assertIn(r"Inno Setup\s+7", build)
        preferred_idx = build.index("if ($Preferred")
        preferred_block = build[preferred_idx:preferred_idx + 900]
        self.assertIn("Test-InnoSetup7Compiler $Preferred", preferred_block)
        self.assertNotIn("ProductMajorPart -ge 7", build)
        self.assertNotIn("FileMajorPart -ge 7", build)
        self.assertNotIn(r"Inno Setup.*\b7\.", build)
        self.assertIn(r"DisplayVersion -match '^7\.'", build)
        workflow = (ROOT / ".github" / "workflows" / "windows-release.yml").read_text(encoding="utf-8")
        self.assertIn("function Test-Inno7", workflow)
        self.assertIn(r"Inno Setup\s+7", workflow)
        self.assertNotIn("ProductMajorPart -ge 7", workflow)
        self.assertNotIn("FileMajorPart -ge 7", workflow)


if __name__ == "__main__":
    unittest.main()
