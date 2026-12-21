import os
import sys
import tempfile
import unittest

from PyQt6.QtWidgets import QApplication

from engine.tool_router import ToolRouter
from engine.tool_tiers import TIER_1, get_tool_tier
from services.document_parser import parse_document
from services.knowledge_index import KnowledgeIndexer, KnowledgeRetriever
from ui.components.workspaces import KnowledgeWorkspace
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestKnowledgeRAG(unittest.TestCase):
    def test_parse_all_supported_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            # TXT / Code / CSV
            txt_p = os.path.join(tmp, "notes.txt")
            with open(txt_p, "w", encoding="utf-8") as f:
                f.write("Luna uses a split-brain LLM architecture with local Magnitude.")
            self.assertIn("split-brain", parse_document(txt_p).full_text)

            csv_p = os.path.join(tmp, "metrics.csv")
            with open(csv_p, "w", encoding="utf-8") as f:
                f.write("model,vram_gb\nRealVisXL,6.5\n")
            self.assertIn("RealVisXL | 6.5", parse_document(csv_p).full_text)

            py_p = os.path.join(tmp, "sample.py")
            with open(py_p, "w", encoding="utf-8") as f:
                f.write("def greet(name):\n    return f'Hello {name}'\n")
            self.assertIn("def greet", parse_document(py_p).full_text)

            # DOCX
            from docx import Document

            docx_p = os.path.join(tmp, "spec.docx")
            doc = Document()
            doc.add_paragraph("Project Apollo launch checklist")
            doc.save(docx_p)
            self.assertIn("Apollo launch checklist", parse_document(docx_p).full_text)

            # XLSX
            from openpyxl import Workbook

            xlsx_p = os.path.join(tmp, "budget.xlsx")
            wb = Workbook()
            ws = wb.active
            ws.title = "Q4"
            ws.append(["Category", "Amount"])
            ws.append(["Compute", 450])
            wb.save(xlsx_p)
            xlsx_txt = parse_document(xlsx_p).full_text
            self.assertIn("[Sheet: Q4]", xlsx_txt)
            self.assertIn("Compute | 450", xlsx_txt)

            # PPTX
            from pptx import Presentation

            pptx_p = os.path.join(tmp, "deck.pptx")
            prs = Presentation()
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = "Quarterly Roadmap"
            prs.save(pptx_p)
            pptx_txt = parse_document(pptx_p).full_text
            self.assertIn("[Slide 1]", pptx_txt)
            self.assertIn("Quarterly Roadmap", pptx_txt)

            # Missing file graceful error
            missing = parse_document(os.path.join(tmp, "nope.pdf"))
            self.assertTrue(missing.error)

    def test_persistence_incremental_indexing_and_hybrid_retrieval(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "mem.db")
            doc_path = os.path.join(tmp, "architecture.md")
            with open(doc_path, "w", encoding="utf-8") as f:
                f.write(
                    "# Luna Architecture\n\n"
                    "Kokoro ONNX provides low-latency local voice synthesis.\n"
                    "ComfyUI handles SDXL and Wan video generation with an 8GB VRAM semaphore."
                )

            store = MemoryStore(db_path)
            indexer = KnowledgeIndexer(store)

            res1 = indexer.index_file(doc_path, source_type="document")
            self.assertEqual(res1["status"], "indexed")
            self.assertGreaterEqual(res1["chunks"], 1)

            # Second run without changes should be skipped as unchanged
            res2 = indexer.index_file(doc_path, source_type="document")
            self.assertEqual(res2["status"], "unchanged")

            # Add a past chat session and index it
            sid = store.create_session("GPU Tuning Chat")
            store.add_message("user", "How should we configure ComfyUI for 8GB VRAM?", session_id=sid)
            store.add_message("assistant", "Use --lowvram and limit concurrent jobs to 1.", session_id=sid)
            self.assertEqual(indexer.index_chat_sessions(), 1)

            # Re-open MemoryStore from disk to verify persistence
            reloaded = MemoryStore(db_path)
            docs = reloaded.list_knowledge_documents(source_type="document")
            self.assertEqual(len(docs), 1)
            self.assertEqual(docs[0]["title"], "architecture.md")

            retriever = KnowledgeRetriever(reloaded)
            hits_docs = retriever.search("Kokoro local voice synthesis", scope="documents", top_k=3)
            self.assertGreaterEqual(len(hits_docs), 1)
            self.assertIn("Kokoro ONNX", hits_docs[0].content)

            hits_chats = retriever.search("ComfyUI 8GB VRAM lowvram", scope="chats", top_k=3)
            self.assertGreaterEqual(len(hits_chats), 1)
            self.assertIn("--lowvram", hits_chats[0].content)

            # ToolRouter + Tier check
            self.assertEqual(get_tool_tier("knowledge_search"), TIER_1)
            router = ToolRouter(app_index={}, memory_store=reloaded)
            out = router.execute_tool_call("knowledge_search", {"query": "Kokoro voice", "scope": "all"})
            self.assertIn("architecture.md", out)

    def test_knowledge_workspace_persists_and_removes_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt_p = os.path.join(tmp, "guide.txt")
            with open(txt_p, "w", encoding="utf-8") as f:
                f.write("Offline RAG guide content.")

            store = MemoryStore(":memory:")
            KnowledgeIndexer(store).index_file(txt_p, source_type="document")

            ws = KnowledgeWorkspace(store)
            self.assertEqual(len(store.list_knowledge_documents(source_type="document")), 1)
            doc_id = store.list_knowledge_documents(source_type="document")[0]["id"]
            ws._remove_document(doc_id)
            self.assertEqual(len(store.list_knowledge_documents(source_type="document")), 0)


if __name__ == "__main__":
    unittest.main()
