"""Offline tests for automatic Cloudflare WARP installation."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import warp_installer as w  # noqa: E402

FAKE_WARP = r"C:\Program Files\Cloudflare\Cloudflare WARP\warp-cli.exe"


class WarpInstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.state = self.tmp / "warp_install_state.json"
        self.log = self.tmp / "warp-install.log"
        self.msi = self.tmp / "fake.msi"
        self.msi.write_bytes(w._MSI_MAGIC + b"\0" * 1024)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _common_patches(self):
        return (
            mock.patch.object(w, "WARP_INSTALL_STATE_FILE", self.state),
            mock.patch.object(w, "WARP_INSTALL_LOG_FILE", self.log),
            mock.patch.object(w, "DEST_DIR", self.tmp),
        )

    def test_existing_client_skips_download_and_install(self) -> None:
        p1, p2, p3 = self._common_patches()
        # Seed a previous failure so we can verify stale state is cleared.
        self.state.write_text(
            json.dumps(
                {
                    "in_progress": False,
                    "attempts": 2,
                    "next_attempt_ts": time.time() + 3600,
                    "last_error": "old failure",
                }
            ),
            encoding="utf-8",
        )
        with p1, p2, p3, \
             mock.patch.object(w, "find_warp_cli", return_value=FAKE_WARP), \
             mock.patch.object(w, "_download_warp_msi") as download, \
             mock.patch.object(w, "_run_msi_install") as install:
            ok, detail = w.ensure_warp_client(force=True)
        self.assertTrue(ok)
        self.assertEqual(detail, FAKE_WARP)
        download.assert_not_called()
        install.assert_not_called()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["attempts"], 0)
        self.assertEqual(state["next_attempt_ts"], 0)
        self.assertEqual(state["last_error"], "")

    def test_missing_client_downloads_installs_and_records_success(self) -> None:
        p1, p2, p3 = self._common_patches()
        with p1, p2, p3, \
             mock.patch.object(w, "find_warp_cli", side_effect=[None, None, None, FAKE_WARP]), \
             mock.patch.object(w, "_download_warp_msi", return_value=self.msi) as download, \
             mock.patch.object(w, "_run_msi_install", return_value=(0, "installed")) as install, \
             mock.patch.object(w, "_ensure_warp_service_running") as start_service, \
             mock.patch.object(w, "_find_warp_after_install", return_value=FAKE_WARP) as wait:
            ok, detail = w.ensure_warp_client(force=False)
        self.assertTrue(ok)
        self.assertEqual(detail, FAKE_WARP)
        download.assert_called_once_with()
        install.assert_called_once_with(self.msi)
        start_service.assert_called_once_with()
        wait.assert_called_once()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["attempts"], 0)
        self.assertEqual(state["next_attempt_ts"], 0)
        self.assertEqual(state["installed_path"], FAKE_WARP)
        self.assertFalse(self.msi.exists(), "downloaded MSI should be cleaned up")

    def test_failure_sets_cooldown_and_force_bypasses_it(self) -> None:
        p1, p2, p3 = self._common_patches()
        with p1, p2, p3, \
             mock.patch.object(w, "find_warp_cli", return_value=None), \
             mock.patch.object(w, "_download_warp_msi", side_effect=RuntimeError("network down")) as download:
            ok1, detail1 = w.ensure_warp_client(force=False)
            ok2, detail2 = w.ensure_warp_client(force=False)
            self.assertFalse(ok1)
            self.assertIn("network down", detail1)
            self.assertFalse(ok2)
            self.assertIn("paused", detail2)
            self.assertEqual(download.call_count, 1, "cooldown must skip repeated downloads")
            ok3, _ = w.ensure_warp_client(force=True)
            self.assertFalse(ok3)
            self.assertEqual(download.call_count, 2, "force should bypass the cooldown")

    def test_declined_uac_reports_clear_message(self) -> None:
        p1, p2, p3 = self._common_patches()
        with p1, p2, p3, \
             mock.patch.object(w, "find_warp_cli", return_value=None), \
             mock.patch.object(w, "_download_warp_msi", return_value=self.msi), \
             mock.patch.object(w, "_run_msi_install", return_value=(w.UAC_CANCELLED_EXIT_CODE, "declined")):
            ok, detail = w.ensure_warp_client(force=True)
        self.assertFalse(ok)
        self.assertIn("administrator approval was declined", detail)
        self.assertFalse(self.msi.exists())

    def test_status_reports_live_and_stale_in_progress_flags(self) -> None:
        import time

        p1, p2, p3 = self._common_patches()
        with p1, p2, p3:
            self.state.write_text(
                json.dumps({"in_progress": True, "started_ts": time.time(), "attempts": 0}),
                encoding="utf-8",
            )
            live = w.get_warp_install_status()
            self.assertTrue(live["in_progress"])

            self.state.write_text(
                json.dumps({"in_progress": True, "started_ts": time.time() - 3600, "attempts": 1}),
                encoding="utf-8",
            )
            stale = w.get_warp_install_status()
            self.assertFalse(stale["in_progress"])

    def test_busy_installer_mutex_returns_in_progress_without_cooldown(self) -> None:
        p1, p2, p3 = self._common_patches()
        fake_lock = mock.MagicMock()
        fake_lock.__enter__.return_value = False
        fake_lock.__exit__.return_value = False
        with p1, p2, p3, \
             mock.patch.object(w, "find_warp_cli", return_value=None), \
             mock.patch.object(w, "named_mutex_lock", return_value=fake_lock), \
             mock.patch.object(w, "_download_warp_msi") as download:
            ok, detail = w.ensure_warp_client(force=True)
        self.assertFalse(ok)
        self.assertIn("already in progress", detail)
        download.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_validate_msi_rejects_wrong_file(self) -> None:
        bad = self.tmp / "bad.msi"
        bad.write_bytes(b"<html>not an installer</html>")
        with self.assertRaises(RuntimeError):
            w._validate_msi(bad)

    def test_validate_msi_rejects_truncated_package(self) -> None:
        small = self.tmp / "small.msi"
        small.write_bytes(w._MSI_MAGIC + b"0" * 20)
        with self.assertRaises(RuntimeError):
            w._validate_msi(small)

    def test_non_admin_install_uses_elevated_powershell_with_quoted_path(self) -> None:
        spaced = Path(r"C:\Users\First Last\AppData\Local\Temp\opencode-unlimited-warp\warp.msi")
        with mock.patch.object(w, "is_admin", return_value=False), \
             mock.patch.object(w, "run_hidden") as run_hidden:
            run_hidden.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            rc, _out = w._run_msi_install(spaced)
        self.assertEqual(rc, 0)
        argv = run_hidden.call_args[0][0]
        self.assertEqual(argv[0], "powershell.exe")
        script = argv[-1]
        self.assertIn("-Verb RunAs", script)
        self.assertIn(f'/i "{spaced}" /qn /norestart', script)

    def test_admin_install_calls_msiexec_directly(self) -> None:
        with mock.patch.object(w, "is_admin", return_value=True), \
             mock.patch.object(w, "run_hidden") as run_hidden:
            run_hidden.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            rc, _out = w._run_msi_install(self.msi)
        self.assertEqual(rc, 0)
        argv = run_hidden.call_args[0][0]
        self.assertEqual(argv[:2], ["msiexec.exe", "/i"])
        self.assertIn(str(self.msi), argv)
        self.assertIn("/qn", argv)


if __name__ == "__main__":
    unittest.main()
