import unittest
from unittest.mock import MagicMock, patch

from engine.tool_router import ToolRouter
from engine.tool_tiers import TIER_1, get_tool_tier
from services.web_research import (
    DeepResearchPipeline,
    WebPageResult,
    _is_safe_public_url,
    extract_readable_html,
    fetch_web_page,
)


class TestStage6WebResearch(unittest.TestCase):
    def test_html_extractor_and_ssrf_guard(self):
        html_doc = (
            "<html><head><title>Luna Docs</title><style>body{color:red;}</style></head>"
            "<body><nav>Home | About</nav><main><h1>Overview</h1>"
            "<p>Luna runs locally on Windows.</p></main>"
            "<script>alert('xss')</script></body></html>"
        )
        title, text = extract_readable_html(html_doc)
        self.assertEqual(title, "Luna Docs")
        self.assertIn("Overview", text)
        self.assertIn("Luna runs locally on Windows.", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("color:red", text)
        self.assertNotIn("Home | About", text)

        self.assertTrue(_is_safe_public_url("https://example.com/article"))
        self.assertFalse(_is_safe_public_url("http://127.0.0.1:10100/v1"))
        self.assertFalse(_is_safe_public_url("http://localhost:8188"))
        self.assertFalse(_is_safe_public_url("http://192.168.1.10/admin"))
        self.assertFalse(_is_safe_public_url("file:///C:/Windows/win.ini"))

    def test_web_fetch_tool_and_router(self):
        self.assertEqual(get_tool_tier("web_fetch"), TIER_1)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.url = "https://example.com/guide"
        mock_resp.headers = {"content-type": "text/html; charset=utf-8"}
        mock_resp.text = "<html><title>Guide</title><body><p>Hello world</p></body></html>"

        with patch("services.web_research.httpx.get", return_value=mock_resp):
            res = fetch_web_page("https://example.com/guide")
            self.assertEqual(res.title, "Guide")
            self.assertIn("Hello world", res.text)

            router = ToolRouter(app_index={})
            out = router.execute_tool_call("web_fetch", {"url": "https://example.com/guide"})
            self.assertIn("Title: Guide", out)
            self.assertIn("Hello world", out)

    def test_deep_research_pipeline_synthesis(self):
        mock_llm = MagicMock()
        mock_llm.generate_response.return_value = "## Report\nSynthesized answer [1](https://example.com/a)."

        fake_sources = [
            {"title": "Source A", "url": "https://example.com/a"},
            {"title": "Source B", "url": "https://example.com/b"},
        ]
        fake_page = WebPageResult(
            url="https://example.com/a",
            title="Source A",
            text="Local inference reduces latency.",
        )

        with patch("services.web_research.search_web_sources", return_value=fake_sources), patch(
            "services.web_research.fetch_web_page", return_value=fake_page
        ):
            pipe = DeepResearchPipeline(mock_llm)
            report = pipe.run("local inference latency", mode="Deep Research")
            self.assertIn("Synthesized answer", report.markdown)
            self.assertGreaterEqual(len(report.sources), 1)
            # Verify <source> delimiter framing was passed to LLM
            sent_msgs = mock_llm.generate_response.call_args[0][0]
            self.assertIn("<source", sent_msgs[1]["content"])


if __name__ == "__main__":
    unittest.main()
