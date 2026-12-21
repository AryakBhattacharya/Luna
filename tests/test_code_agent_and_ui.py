import os
import sys
import tempfile
import unittest

from PyQt6.QtWidgets import QApplication

from engine.tool_router import ToolRouter
from engine.tool_tiers import TIER_1, TIER_2, get_tool_tier
from engine.tools.workspace_tools import WorkspaceTools
from ui.components.chat_bubble import ChatBubble, _CodeBlockWidget, _split_markdown_blocks


_APP = QApplication.instance() or QApplication(sys.argv)


class TestCodeAgentAndUI(unittest.TestCase):
    def test_file_read_line_range_and_file_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "app.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write("def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n")

            sliced = WorkspaceTools.file_read(p, start_line=4, end_line=5)
            self.assertIn("4: def mul(a, b):", sliced)
            self.assertNotIn("def add", sliced)

            # Ambiguous match without replace_all should fail safely
            amb = WorkspaceTools.file_edit(p, "return a", "return int(a)")
            self.assertIn("matched 2 times", amb)

            # Unique match succeeds and returns unified diff
            ok = WorkspaceTools.file_edit(p, "    return a + b", "    return int(a) + int(b)")
            self.assertIn("Edited", ok)
            self.assertIn("-    return a + b", ok)
            self.assertIn("+    return int(a) + int(b)", ok)

            # Missing target fails cleanly
            miss = WorkspaceTools.file_edit(p, "nonexistent_code()", "pass")
            self.assertIn("not found", miss)

    def test_grep_search_and_router_tiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".git"))
            with open(os.path.join(tmp, ".git", "config"), "w", encoding="utf-8") as f:
                f.write("needle_ignored\n")
            with open(os.path.join(tmp, "main.py"), "w", encoding="utf-8") as f:
                f.write("def compute_score():\n    return 42\n")
            with open(os.path.join(tmp, "notes.txt"), "w", encoding="utf-8") as f:
                f.write("compute_score is documented here\n")

            self.assertEqual(get_tool_tier("grep_search"), TIER_1)
            self.assertEqual(get_tool_tier("file_edit"), TIER_2)

            router = ToolRouter(app_index={})
            res_py = router.execute_tool_call(
                "grep_search",
                {"pattern": "compute_score", "directory": tmp, "file_pattern": "*.py"},
            )
            self.assertIn("main.py:1:", res_py)
            self.assertNotIn("notes.txt", res_py)

            res_ign = router.execute_tool_call(
                "grep_search",
                {"pattern": "needle_ignored", "directory": tmp},
            )
            self.assertIn("No matches", res_ign)

    def test_chat_bubble_code_blocks_and_copy(self):
        msg = "Here is a helper:\n\n```python\ndef hello():\n    return 'world'\n```\n\nDone."
        blocks = _split_markdown_blocks(msg)
        self.assertEqual(len(blocks), 3)
        self.assertEqual(blocks[1][0], "code")
        self.assertEqual(blocks[1][1], "python")

        bubble = ChatBubble(msg, is_user=False)
        code_widgets = bubble.findChildren(_CodeBlockWidget)
        self.assertEqual(len(code_widgets), 1)
        code_widgets[0].copy_code_btn.click()
        self.assertEqual(QApplication.clipboard().text(), "def hello():\n    return 'world'")
        self.assertEqual(code_widgets[0].copy_code_btn.text(), "Copied")


if __name__ == "__main__":
    unittest.main()
