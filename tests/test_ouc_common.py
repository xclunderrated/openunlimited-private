"""Offline tests for shared cache cleanup helpers."""

from __future__ import annotations

import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import ouc_common as oc  # noqa: E402


class OucCommonTests(unittest.TestCase):
    def test_clear_transient_caches_preserves_state_and_tool_binaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            appdata = root / "appdata"

            share = home / ".local" / "share" / "opencode"
            storage = share / "storage"
            storage.mkdir(parents=True)
            (storage / "blob").write_text("x", encoding="utf-8")
            fingerprint = share / "olliecode-fingerprint.json"
            fingerprint.write_text("{}", encoding="utf-8")
            state_file = home / ".local" / "state" / "opencode" / "service.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text("{}", encoding="utf-8")

            tool_bin = home / ".cache" / "opencode" / "bin" / "rg.exe"
            tool_bin.parent.mkdir(parents=True)
            tool_bin.write_text("bin", encoding="utf-8")
            stale_cache = home / ".cache" / "opencode" / "stale.tmp"
            stale_cache.write_text("old", encoding="utf-8")
            app_cache = appdata / "opencode" / "cache"
            app_cache.mkdir(parents=True)
            (app_cache / "entry").write_text("old", encoding="utf-8")

            cleared = oc.clear_transient_opencode_caches(home, appdata)

            self.assertFalse(storage.exists())
            self.assertFalse(fingerprint.exists())
            self.assertFalse(stale_cache.exists())
            self.assertFalse(app_cache.exists())
            self.assertTrue(tool_bin.exists())
            self.assertTrue(state_file.exists())
            self.assertIn("storage", cleared)
            self.assertIn("stale.tmp", cleared)


if __name__ == "__main__":
    unittest.main()


class FreshPrefixTests(unittest.TestCase):
    def test_remember_used_prefixes_preserves_existing_and_caps(self) -> None:
        import contextlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:1::/64"], "hops": 4}),
                encoding="utf-8",
            )

            @contextlib.contextmanager
            def noop_lock(*args, **kwargs):
                yield

            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(oc, "state_file_lock", noop_lock):
                oc.remember_used_prefixes("2606:4700:2::1234", "not-an-ip")
                oc.remember_used_prefixes("2606:4700:1::99")
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["blacklist"], ["2606:4700:2::", "2606:4700:1::"])
                self.assertEqual(saved["hops"], 4)
                self.assertTrue(oc.is_used_prefix("2606:4700:2::abcd"))
                self.assertFalse(oc.is_used_prefix("2606:4700:3::1"))

    def test_hop_fresh_once_rejects_used_candidate_and_retries(self) -> None:
        import contextlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:100::"]}), encoding="utf-8"
            )

            @contextlib.contextmanager
            def fake_mutex(name, timeout=0.0):
                yield True

            @contextlib.contextmanager
            def noop_lock(*args, **kwargs):
                yield

            candidates = ["2606:4700:100::1", "2606:4700:200::1"]
            calls = []

            def fake_hop(warp_bin, max_reg_tries=3):
                calls.append((warp_bin, max_reg_tries))
                return candidates.pop(0)

            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(oc, "state_file_lock", noop_lock), \
                 mock.patch.object(oc, "named_mutex_lock", fake_mutex), \
                 mock.patch.object(oc, "_hop_once_locked", fake_hop):
                result = oc.hop_fresh_once("warp-cli", max_reg_tries=5, max_attempts=4)
                self.assertEqual(result, "2606:4700:200::1")
                self.assertEqual(calls, [("warp-cli", 5), ("warp-cli", 5)])
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertIn("2606:4700:200::", saved["blacklist"])
                self.assertIn("2606:4700:100::", saved["blacklist"])

    def test_hop_fresh_once_fails_closed_when_all_candidates_used(self) -> None:
        import contextlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:100::"]}), encoding="utf-8"
            )

            @contextlib.contextmanager
            def fake_mutex(name, timeout=0.0):
                yield True

            @contextlib.contextmanager
            def noop_lock(*args, **kwargs):
                yield

            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(oc, "state_file_lock", noop_lock), \
                 mock.patch.object(oc, "named_mutex_lock", fake_mutex), \
                 mock.patch.object(oc, "_hop_once_locked", lambda *a, **k: "2606:4700:100::9"):
                self.assertEqual(oc.hop_fresh_once("warp-cli", max_attempts=3), "")
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["blacklist"], ["2606:4700:100::"])

    def test_reregister_fresh_locked_does_not_reacquire_mutex(self) -> None:
        import contextlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(
                json.dumps({"blacklist": ["2606:4700:100::"]}), encoding="utf-8"
            )

            @contextlib.contextmanager
            def forbidden_mutex(*args, **kwargs):
                raise AssertionError("reregister_fresh_locked must not acquire WarpOp mutex")
                yield

            @contextlib.contextmanager
            def noop_lock(*args, **kwargs):
                yield

            reg_calls = []
            egress = ["2606:4700:100::5", "2606:4700:300::5"]

            def fake_reg(warp_bin, max_attempts=3):
                reg_calls.append(max_attempts)
                return True, "registered"

            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(oc, "state_file_lock", noop_lock), \
                 mock.patch.object(oc, "named_mutex_lock", forbidden_mutex), \
                 mock.patch.object(oc, "warp_reregister", fake_reg), \
                 mock.patch.object(oc, "warp_apply_scope", lambda *a, **k: None), \
                 mock.patch.object(oc, "run_warp", lambda *a, **k: (0, "")), \
                 mock.patch.object(oc, "warp_scope_ready", lambda *a, **k: True), \
                 mock.patch.object(oc, "get_egress_v6", lambda *a, **k: egress.pop(0)), \
                 mock.patch.object(oc, "time") as fake_time, \
                 mock.patch.object(oc, "is_cloudflare_v6", lambda addr: True):
                fake_time.sleep = lambda *a, **k: None
                ok, msg, v6 = oc.reregister_fresh_locked(
                    "warp-cli", max_reg_tries=3, max_attempts=5, wait_ready=2.0
                )
            self.assertTrue(ok, msg)
            self.assertEqual(v6, "2606:4700:300::5")
            self.assertEqual(reg_calls, [3, 3])
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertIn("2606:4700:300::", saved["blacklist"])

    def test_seed_used_prefixes_from_guard_log(self) -> None:
        import contextlib
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "guard" / "state.json"
            log_file = Path(tmp) / "guard" / "guard.log"
            state_file.parent.mkdir(parents=True)
            state_file.write_text(json.dumps({"blacklist": []}), encoding="utf-8")
            log_file.write_text(
                "12-25 10:00:00 rotated #3: 2606:4700:111::1 -> 2606:4700:222::2\n"
                "12-25 10:01:00 wall detected — rotating WARP /64 (was: 2606:4700:333::3)\n",
                encoding="utf-8",
            )

            @contextlib.contextmanager
            def noop_lock(*args, **kwargs):
                yield

            with mock.patch.object(oc, "GUARD_STATE_FILE", state_file), \
                 mock.patch.object(oc, "GUARD_LOG_FILE", log_file), \
                 mock.patch.object(oc, "state_file_lock", noop_lock):
                added = oc.seed_used_prefixes_from_guard_log()
                self.assertEqual(
                    set(added),
                    {"2606:4700:111::", "2606:4700:222::", "2606:4700:333::"},
                )
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(
                    set(saved["blacklist"]),
                    {"2606:4700:111::", "2606:4700:222::", "2606:4700:333::"},
                )
