import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

from PyQt6.QtCore import QMimeData, QPointF, Qt, QUrl
from PyQt6.QtGui import QDropEvent
from PyQt6.QtWidgets import QApplication

from engine.conversation_manager import ConversationManager
from ui.main_window import ChatInputEdit
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestStage4ContextAndUX(unittest.TestCase):
    def test_session_summary_and_export_md_json(self):
        store = MemoryStore(":memory:")
        sid = store.create_session("Architecture Review")
        store.add_message("user", "How does Luna route models?", session_id=sid)
        store.add_message("assistant", "It uses split-brain routing.", session_id=sid)
        store.set_session_summary(sid, "- Discussed split-brain LLM routing.")

        self.assertEqual(store.get_session_summary(sid), "- Discussed split-brain LLM routing.")

        md = store.export_session(sid, fmt="md")
        self.assertIn("# Architecture Review", md)
        self.assertIn("**Summary:** - Discussed split-brain LLM routing.", md)
        self.assertIn("**You**: How does Luna route models?", md)

        raw_json = store.export_session(sid, fmt="json")
        data = json.loads(raw_json)
        self.assertEqual(data["title"], "Architecture Review")
        self.assertEqual(len(data["messages"]), 2)

    def test_incognito_mode_and_luna_md_workspace_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            luna_md = os.path.join(tmp, "LUNA.md")
            with open(luna_md, "w", encoding="utf-8") as f:
                f.write("Always use type hints and pytest style.")

            cm = ConversationManager()
            cm.memory_store = MemoryStore(":memory:")
            cm.llm = MagicMock()
            cm.llm.generate_response.return_value = "Got it."
            cm.agent_loop = MagicMock()
            cm.agent_loop.run.return_value = MagicMock(used_tools=False, cancelled=False)

            cm.set_active_workspace(tmp)
            ws_instr = cm._get_workspace_instructions()
            self.assertIn("Always use type hints", ws_instr)
            self.assertIn("Always use type hints", cm._build_tool_router_prompt())

            # Incognito mode should keep history in memory but write 0 rows to MemoryStore
            cm.set_incognito(True)
            sid = cm.new_chat()
            self.assertEqual(sid, "")
            cm.handle_user_input("Hello privately")
            self.assertEqual(len(cm.history), 2)
            self.assertEqual(len(cm.memory_store.list_sessions()), 0)

    def test_chat_input_drag_and_drop_emits_local_file(self):
        edit = ChatInputEdit()
        dropped = []
        edit.file_dropped.connect(dropped.append)

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(os.path.abspath(__file__))])
        ev = QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        edit.dropEvent(ev)
        self.assertEqual(len(dropped), 1)
        self.assertTrue(dropped[0].endswith("test_stage4_context_and_ux.py"))


if __name__ == "__main__":
    unittest.main()
