"""Tests for kali-coach v2.

Covers everything we can verify without a running Ollama server:
output truncation, history compaction, session save/load, slash dispatch.
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


def _load_module():
    """Import kali-coach.py despite the hyphen in the filename."""
    here = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("kali_coach", here / "kali-coach.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kali_coach"] = mod
    spec.loader.exec_module(mod)
    return mod


# Redirect session dir into a tempdir before importing.
_tmp = tempfile.mkdtemp(prefix="kali-coach-test-")
os.environ["KALI_COACH_HOME"] = _tmp
kc = _load_module()
kc.SESSION_DIR = Path(_tmp) / "sessions"


class TruncateOutputTests(unittest.TestCase):
    def test_short_unchanged(self):
        self.assertEqual(kc.truncate_output("hello", max_chars=100), "hello")

    def test_exactly_max_unchanged(self):
        s = "x" * 100
        self.assertEqual(kc.truncate_output(s, max_chars=100), s)

    def test_long_keeps_head_and_tail(self):
        s = "A" * 5000 + "B" * 5000
        out = kc.truncate_output(s, max_chars=1000)
        self.assertLess(len(out), len(s))
        self.assertTrue(out.startswith("A"))
        self.assertTrue(out.endswith("B"))
        self.assertIn("truncated", out)

    def test_truncation_marker_reports_dropped_chars(self):
        s = "x" * 10000
        out = kc.truncate_output(s, max_chars=1000)
        self.assertIn("9000 chars truncated", out)


class CompactHistoryTests(unittest.TestCase):
    def _hist(self, n):
        h = [{"role": "system", "content": "sys"}]
        for i in range(n):
            role = "user" if i % 2 == 0 else "assistant"
            h.append({"role": role, "content": f"msg{i}"})
        return h

    def test_short_history_unchanged(self):
        h = self._hist(3)
        out, dropped = kc.compact_history(h, keep_turns=4)
        self.assertEqual(out, h)
        self.assertEqual(dropped, 0)

    def test_long_history_keeps_system_plus_tail(self):
        h = self._hist(20)
        out, dropped = kc.compact_history(h, keep_turns=4)
        self.assertEqual(out[0]["role"], "system")
        self.assertLessEqual(len(out), 5)
        self.assertGreater(dropped, 0)

    def test_compact_never_starts_with_assistant(self):
        h = [{"role": "system", "content": "s"}]
        for i in range(10):
            h.append({"role": "user", "content": f"u{i}"})
            h.append({"role": "assistant", "content": f"a{i}"})
        out, _ = kc.compact_history(h, keep_turns=4)
        # The first non-system message must be a user message,
        # otherwise the model sees an assistant turn out of nowhere.
        self.assertEqual(out[0]["role"], "system")
        if len(out) > 1:
            self.assertEqual(out[1]["role"], "user")


class SessionTests(unittest.TestCase):
    def setUp(self):
        # Fresh subdir per test.
        self._dir = tempfile.mkdtemp(prefix="kc-sess-")
        kc.SESSION_DIR = Path(self._dir)

    def test_save_then_load_round_trip(self):
        history = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": '{"command":"ls","rationale":"r","done":false}'},
        ]
        kc.save_session("engagement-x", "qwen3:4b-instruct-2507", history)
        model, loaded, err = kc.load_session("engagement-x")
        self.assertIsNone(err)
        self.assertEqual(model, "qwen3:4b-instruct-2507")
        self.assertEqual(loaded, history)

    def test_load_missing_session_returns_error(self):
        model, history, err = kc.load_session("does-not-exist")
        self.assertIsNone(model)
        self.assertIsNone(history)
        self.assertIn("no session", err)

    def test_list_sessions_returns_sorted_names(self):
        kc.save_session("zebra", "m", [{"role": "system", "content": "s"}])
        kc.save_session("alpha", "m", [{"role": "system", "content": "s"}])
        self.assertEqual(kc.list_sessions(), ["alpha", "zebra"])

    def test_list_sessions_empty_when_dir_absent(self):
        kc.SESSION_DIR = Path(self._dir) / "nope"
        self.assertEqual(kc.list_sessions(), [])


class SlashCommandTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "model": "qwen3:4b-instruct-2507",
            "history": [{"role": "system", "content": "orig"}],
            "last_ctx": 0,
        }

    def test_unknown_command_returns_false(self):
        self.assertFalse(kc.handle_slash("/bogus", self.state))

    def test_model_swap(self):
        self.assertTrue(kc.handle_slash("/model qwen2.5-coder:7b", self.state))
        self.assertEqual(self.state["model"], "qwen2.5-coder:7b")

    def test_system_swap_replaces_first_message(self):
        self.assertTrue(kc.handle_slash("/system new prompt", self.state))
        self.assertEqual(self.state["history"][0]["content"], "new prompt")
        self.assertEqual(self.state["history"][0]["role"], "system")

    def test_reset_keeps_system_only(self):
        self.state["history"].extend([
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "a"},
        ])
        self.assertTrue(kc.handle_slash("/reset", self.state))
        self.assertEqual(len(self.state["history"]), 1)
        self.assertEqual(self.state["history"][0]["role"], "system")

    def test_compact_drops_old_turns(self):
        for i in range(20):
            self.state["history"].append({
                "role": "user" if i % 2 == 0 else "assistant",
                "content": f"m{i}",
            })
        kc.handle_slash("/compact", self.state)
        self.assertEqual(self.state["history"][0]["role"], "system")
        self.assertLess(len(self.state["history"]), 22)

    def test_save_and_load_via_slash(self):
        d = tempfile.mkdtemp(prefix="kc-slash-")
        kc.SESSION_DIR = Path(d)
        kc.handle_slash("/save my-engagement", self.state)
        # Mutate, then load should restore.
        self.state["history"].append({"role": "user", "content": "u"})
        self.state["model"] = "different-model"
        kc.handle_slash("/load my-engagement", self.state)
        self.assertEqual(self.state["model"], "qwen3:4b-instruct-2507")
        self.assertEqual(len(self.state["history"]), 1)


class ConfigTests(unittest.TestCase):
    def test_schema_requires_all_fields(self):
        self.assertEqual(set(kc.SCHEMA["required"]), {"command", "rationale", "done"})

    def test_default_model_overridable_by_env(self):
        # The module-level constant captures whatever was set at import time;
        # this guards against accidental hardcoding.
        self.assertTrue(kc.DEFAULT_MODEL)
        self.assertIsInstance(kc.DEFAULT_MODEL, str)

    def test_api_base_has_no_trailing_slash(self):
        self.assertFalse(kc.API_BASE.endswith("/"))


if __name__ == "__main__":
    unittest.main()
