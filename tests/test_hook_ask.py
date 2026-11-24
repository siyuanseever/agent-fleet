import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import dtcc  # noqa: E402

TOOL_INPUT = {"questions": [{
    "question": "迁移可以提吗？", "header": "迁移", "multiSelect": False,
    "options": [{"label": "提 (推荐)", "description": "x"},
                {"label": "先不提", "description": "y"}]}]}


class AskBlockTest(unittest.TestCase):
    def test_窗口关着放行(self):
        self.assertIsNone(dtcc.ask_block(False, TOOL_INPUT))

    def test_窗口开着拦下并给出命令(self):
        out = dtcc.ask_block(True, TOOL_INPUT)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "deny")
        r = out["permissionDecisionReason"]
        self.assertIn('dtcc.py ask "迁移可以提吗？" --options "提 (推荐)|先不提"', r)

    def test_缺字段不炸(self):
        out = dtcc.ask_block(True, {})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
