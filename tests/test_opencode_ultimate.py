"""Offline tests for the ultimate-one/two switcher and shim mode gate."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_spec = importlib.util.spec_from_file_location(
    "opencode_ultimate", ROOT / "scripts" / "opencode_ultimate.py"
)
ou = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ou)

import linux_lane as ll  # noqa: E402


class StripJsoncTests(unittest.TestCase):
    def test_comments_and_trailing_commas_are_removed_outside_strings(self):
        text = (
            "{\n"
            "  // line comment\n"
            '  "url": "http://example.com/a//b",\n'
            "  /* block comment */\n"
            '  "list": [1, 2,],\n'
            "}\n"
        )
        parsed = json.loads(ou._strip_jsonc(text))
        self.assertEqual(parsed, {"url": "http://example.com/a//b", "list": [1, 2]})


class ScrubGatewayConfigTests(unittest.TestCase):
    def test_removes_provider_and_restores_previous_model(self):
        cfg = {
            "provider": {ou.PROVIDER_ID: {}, "other": {"x": 1}},
            "model": f"{ou.PROVIDER_ID}/x",
        }
        out = ou._scrub_gateway_config(cfg, {"prev_model": "openrouter/model-a"})
        self.assertEqual(out["provider"], {"other": {"x": 1}})
        self.assertEqual(out["model"], "openrouter/model-a")

    def test_drops_dangling_gateway_previous_model(self):
        cfg = {"provider": {ou.PROVIDER_ID: {}}, "model": f"{ou.PROVIDER_ID}/x"}
        out = ou._scrub_gateway_config(cfg, {"prev_model": f"{ou.PROVIDER_ID}/old"})
        self.assertNotIn("provider", out)
        self.assertNotIn("model", out)

    def test_non_gateway_model_is_left_alone(self):
        cfg = {"model": "openrouter/keep"}
        out = ou._scrub_gateway_config(cfg, {"prev_model": "ignored"})
        self.assertEqual(out["model"], "openrouter/keep")


class _SwitcherTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = self.tmp / "opencode.jsonc"
        self.state_dir = self.tmp / "ultimate"
        self.mode_file = self.tmp / "ultimate_mode.txt"
        self.stack = self.tmp / "stack"
        self.stack.mkdir()
        self._patches = [
            mock.patch.object(ou, "OPENCODE_CONFIG", self.config),
            mock.patch.object(ou, "STATE_DIR", self.state_dir),
            mock.patch.object(ou, "STATE_FILE", self.state_dir / "state.json"),
            mock.patch.object(ou, "MODE_FILE", self.mode_file),
            mock.patch.object(ou, "STACK_DIR", self.stack),
            mock.patch.object(ou, "_read_api_key", return_value="test-key"),
            mock.patch.object(ou, "_start_ours"),
            mock.patch.object(ou, "_stop_ours", return_value=True),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()
        self._tmp.cleanup()

    def _write_config(self, data: dict) -> None:
        self.config.write_text(json.dumps(data), encoding="utf-8")

    def _config(self) -> dict:
        return json.loads(self.config.read_text(encoding="utf-8"))

    def _state(self) -> dict:
        return json.loads((self.state_dir / "state.json").read_text(encoding="utf-8"))

    def _mode(self) -> str:
        return self.mode_file.read_text(encoding="utf-8").strip()


class SwitchTwoTests(_SwitcherTest):
    def test_writes_provider_and_prefers_live_non_reasoning_model(self):
        self._write_config({"plugins": ["keep-me"], "model": "openrouter/original"})
        with mock.patch.object(ou, "_gateway_healthy", return_value=True), \
             mock.patch.object(ou, "_gateway_models",
                               return_value=["big-pickle", "deepseek-v4.1-flash-free"]):
            self.assertEqual(ou.switch_two(), 0)

        cfg = self._config()
        self.assertEqual(cfg["plugins"], ["keep-me"])
        self.assertEqual(cfg["model"], f"{ou.PROVIDER_ID}/deepseek-v4.1-flash-free")
        provider = cfg["provider"][ou.PROVIDER_ID]
        self.assertEqual(provider["options"]["baseURL"], ou.GATEWAY_BASE)
        self.assertEqual(provider["options"]["apiKey"], "test-key")
        self.assertEqual(self._state()["prev_model"], "openrouter/original")
        self.assertEqual(self._mode(), "two")

    def test_empty_model_list_fails_closed_without_touching_config(self):
        self._write_config({"model": "openrouter/original"})
        with mock.patch.object(ou, "_gateway_healthy", return_value=True), \
             mock.patch.object(ou, "_gateway_models", return_value=[]):
            self.assertEqual(ou.switch_two(), 1)

        cfg = self._config()
        self.assertNotIn("provider", cfg)
        self.assertEqual(cfg["model"], "openrouter/original")
        self.assertEqual(self._mode(), "one")

    def test_never_saves_a_gateway_model_as_previous(self):
        self._write_config({"model": f"{ou.PROVIDER_ID}/stale"})
        with mock.patch.object(ou, "_gateway_healthy", return_value=True), \
             mock.patch.object(ou, "_gateway_models", return_value=["deepseek-v4.1-flash-free"]):
            self.assertEqual(ou.switch_two(), 0)
        self.assertIsNone(self._state()["prev_model"])

    def test_interrupt_rolls_back_to_mode_one(self):
        self._write_config({"model": "openrouter/original"})
        with mock.patch.object(ou, "_gateway_healthy", return_value=True), \
             mock.patch.object(ou, "_gateway_models", side_effect=KeyboardInterrupt):
            self.assertEqual(ou.switch_two(), 1)

        cfg = self._config()
        self.assertNotIn("provider", cfg)
        self.assertEqual(cfg["model"], "openrouter/original")
        self.assertEqual(self._mode(), "one")


class SwitchOneTests(_SwitcherTest):
    def test_restores_previous_model_and_removes_provider(self):
        self._write_config({
            "plugins": ["keep-me"],
            "provider": {ou.PROVIDER_ID: {}, "other": {}},
            "model": f"{ou.PROVIDER_ID}/x",
        })
        self.state_dir.mkdir()
        (self.state_dir / "state.json").write_text(
            json.dumps({"prev_model": "openrouter/original"}), encoding="utf-8"
        )
        with mock.patch.object(ou, "_gateway_healthy", return_value=False), \
             mock.patch.object(ou, "_verify_lane", return_value=True):
            self.assertEqual(ou.switch_one(), 0)

        cfg = self._config()
        self.assertEqual(cfg["plugins"], ["keep-me"])
        self.assertEqual(cfg["provider"], {"other": {}})
        self.assertEqual(cfg["model"], "openrouter/original")
        self.assertEqual(self._mode(), "one")

    def test_drops_dangling_gateway_model(self):
        self._write_config({"provider": {ou.PROVIDER_ID: {}},
                            "model": f"{ou.PROVIDER_ID}/x"})
        self.state_dir.mkdir()
        (self.state_dir / "state.json").write_text(
            json.dumps({"prev_model": f"{ou.PROVIDER_ID}/old"}), encoding="utf-8"
        )
        with mock.patch.object(ou, "_gateway_healthy", return_value=False), \
             mock.patch.object(ou, "_verify_lane", return_value=True):
            self.assertEqual(ou.switch_one(), 0)

        cfg = self._config()
        self.assertNotIn("provider", cfg)
        self.assertNotIn("model", cfg)

    def test_healthy_gateway_without_stack_warns_but_completes(self):
        self._write_config({"model": "openrouter/original"})
        with mock.patch.object(ou, "_gateway_healthy", return_value=True), \
             mock.patch.object(ou, "_verify_lane", return_value=True):
            self.assertEqual(ou.switch_one(), 0)
        self.assertEqual(self._config()["model"], "openrouter/original")


class ShimUltimateModeTests(unittest.TestCase):
    def test_mode_file_normalization(self):
        with tempfile.TemporaryDirectory() as tmp:
            lane = Path(tmp)
            with mock.patch.object(ll, "LANE_DIR", lane):
                self.assertEqual(ll._ultimate_mode(), "one")
                (lane / "ultimate_mode.txt").write_text("two\n", encoding="utf-8")
                self.assertEqual(ll._ultimate_mode(), "two")
                (lane / "ultimate_mode.txt").write_text("garbage", encoding="utf-8")
                self.assertEqual(ll._ultimate_mode(), "one")

    def test_env_override_forces_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(ll, "LANE_DIR", Path(tmp)), \
                 mock.patch.dict(os.environ, {"OUC_OFF": "1"}):
                self.assertEqual(ll._ultimate_mode(), "two")


if __name__ == "__main__":
    unittest.main()
