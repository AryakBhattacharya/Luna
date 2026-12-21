import os
import sys
import tempfile
import unittest

from PyQt6.QtWidgets import QApplication

from engine.tool_router import ToolRouter
from engine.tool_tiers import TIER_1, get_tool_tier
from services.data_analyzer import analyze_tabular_file
from ui.components.chat_bubble import _MD_IMAGE_RE
from ui.components.workspaces import KnowledgeWorkspace
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestStage8DataAnalysis(unittest.TestCase):
    def test_csv_summary_groupby_correlation_and_chart(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = os.path.join(tmp, "sales.csv")
            with open(csv_p, "w", encoding="utf-8") as f:
                f.write("region,revenue,units\nNorth,100,10\nSouth,200,20\nNorth,150,15\n")

            s = analyze_tabular_file(csv_p, operation="summary")
            self.assertTrue(s.success)
            self.assertIn("3 rows x 3 cols", s.summary_text)
            self.assertIn("North (2)", s.summary_text)

            g = analyze_tabular_file(csv_p, operation="groupby", group_by="region", value_col="revenue")
            self.assertTrue(g.success)
            self.assertIn("250", g.summary_text)

            c = analyze_tabular_file(csv_p, operation="correlation")
            self.assertTrue(c.success)
            self.assertIn("1.0", c.summary_text)

            ch = analyze_tabular_file(
                csv_p,
                operation="chart",
                chart_type="bar",
                chart_x="region",
                chart_y="revenue",
                out_dir=tmp,
            )
            self.assertTrue(ch.success)
            self.assertTrue(os.path.isfile(ch.chart_path))
            self.assertGreater(os.path.getsize(ch.chart_path), 1000)

    def test_xlsx_tool_router_and_local_image_regex(self):
        self.assertEqual(get_tool_tier("analyze_data"), TIER_1)
        with tempfile.TemporaryDirectory() as tmp:
            from openpyxl import Workbook

            xlsx_p = os.path.join(tmp, "data.xlsx")
            wb = Workbook()
            ws = wb.active
            ws.append(["item", "cost"])
            ws.append(["GPU", 500])
            ws.append(["RAM", 120])
            wb.save(xlsx_p)

            router = ToolRouter(app_index={})
            out = router.execute_tool_call("analyze_data", {"path": xlsx_p, "operation": "summary"})
            self.assertIn("2 rows x 2 cols", out)

            # Verify ChatBubble regex matches file:/// URIs
            urls = _MD_IMAGE_RE.findall("Here is your chart:\n\n![Chart](file:///D:/Project/Luna/chart.png)")
            self.assertEqual(urls, ["file:///D:/Project/Luna/chart.png"])

    def test_knowledge_workspace_inline_fact_delete(self):
        store = MemoryStore(":memory:")
        store.set_fact("editor", "VS Code")
        ws = KnowledgeWorkspace(store)
        self.assertEqual(store.get_all_facts()["editor"], "VS Code")
        ws._delete_fact("editor")
        self.assertNotIn("editor", store.get_all_facts())


if __name__ == "__main__":
    unittest.main()
