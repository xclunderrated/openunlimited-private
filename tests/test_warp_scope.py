"""Offline tests for WARP scope/protocol selection."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import ouc_common as oc  # noqa: E402


class WarpScopeTests(unittest.TestCase):
    def _apply(
        self,
        scope: str,
        protocol: str,
        mode: str,
        *,
        force: bool = False,
        set_protocol: bool = False,
        connected: bool = False,
    ):
        calls: list[list[str]] = []

        def fake_run_warp(args, warp_bin=None, timeout=15.0):
            calls.append(list(args))
            return 0, "Success"

        with mock.patch.object(oc, "run_warp", side_effect=fake_run_warp), \
             mock.patch.object(oc, "warp_status", return_value=(connected, mode, "Connected")), \
             mock.patch.object(oc, "warp_tunnel_protocol", return_value=protocol), \
             mock.patch.object(oc, "warp_mode", return_value=mode):
            oc.warp_apply_scope("warp-cli.exe", scope, force_mode=force, set_protocol=set_protocol)
        return calls

    def test_isolated_switches_wireguard_to_masque_before_proxy_mode(self) -> None:
        calls = self._apply("isolated", "wireguard", "warp")
        self.assertIn(["tunnel", "protocol", "set", "MASQUE"], calls)
        self.assertIn(["proxy", "port", "40000"], calls)
        self.assertIn(["mode", "proxy"], calls)
        self.assertNotIn(["tunnel", "protocol", "set", "WireGuard"], calls)
        self.assertLess(
            calls.index(["tunnel", "protocol", "set", "MASQUE"]),
            calls.index(["mode", "proxy"]),
        )

    def test_isolated_keeps_correct_protocol_and_mode(self) -> None:
        calls = self._apply("isolated", "masque", "proxy")
        self.assertIn(["proxy", "port", "40000"], calls)
        self.assertNotIn(["tunnel", "protocol", "set", "MASQUE"], calls)
        self.assertNotIn(["mode", "proxy"], calls)
        self.assertNotIn(["disconnect"], calls)

    def test_isolated_force_reapplies_protocol_and_mode(self) -> None:
        calls = self._apply("isolated", "masque", "proxy", force=True, set_protocol=True)
        self.assertIn(["tunnel", "protocol", "set", "MASQUE"], calls)
        self.assertIn(["proxy", "port", "40000"], calls)
        self.assertIn(["mode", "proxy"], calls)

    def test_connected_scope_switch_disconnects_then_reconnects(self) -> None:
        calls = self._apply("isolated", "wireguard", "warp", connected=True)
        self.assertIn(["disconnect"], calls)
        self.assertIn(["connect"], calls)
        self.assertLess(calls.index(["disconnect"]), calls.index(["tunnel", "protocol", "set", "MASQUE"]))
        self.assertLess(calls.index(["mode", "proxy"]), calls.index(["connect"]))

    def test_tun_switches_masque_proxy_back_to_wireguard_warp(self) -> None:
        calls = self._apply("tun", "masque", "proxy")
        self.assertIn(["tunnel", "protocol", "set", "WireGuard"], calls)
        self.assertIn(["mode", "warp"], calls)
        self.assertNotIn(["tunnel", "protocol", "set", "MASQUE"], calls)
        self.assertNotIn(["mode", "proxy"], calls)
        self.assertNotIn(["proxy", "port", "40000"], calls)

    def test_tun_leaves_correct_protocol_and_mode_alone(self) -> None:
        calls = self._apply("tun", "wireguard", "warp")
        self.assertEqual(calls, [])

    def test_scope_ready_isolated_requires_proxy_mode_and_socks(self) -> None:
        with mock.patch.object(oc, "warp_status", return_value=(True, "warp", "Connected")), \
             mock.patch("tor_manager.test_socks5_alive", return_value=True):
            self.assertFalse(oc.warp_scope_ready("warp-cli.exe", "isolated", check_socks=True))
        with mock.patch.object(oc, "warp_status", return_value=(True, "proxy", "Connected")), \
             mock.patch("tor_manager.test_socks5_alive", return_value=True):
            self.assertTrue(oc.warp_scope_ready("warp-cli.exe", "isolated", check_socks=True))
        with mock.patch.object(oc, "warp_status", return_value=(True, "proxy", "Connected")), \
             mock.patch("tor_manager.test_socks5_alive", return_value=False):
            self.assertFalse(oc.warp_scope_ready("warp-cli.exe", "isolated", check_socks=True))


if __name__ == "__main__":
    unittest.main()
