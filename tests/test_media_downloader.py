import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from services.media_downloader import (
    _extract_media_from_html,
    clean_input_url,
    detect_platform,
    download_media,
    is_share_or_short_url,
    resolve_media_url,
    strip_tracking_params,
)


class _DummyResp:
    def __init__(self, url: str, text: str = ""):
        self.url = url
        self.text = text


class _DummyClient:
    def __init__(self, resp: _DummyResp):
        self._resp = resp

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url: str):
        return self._resp


class TestMediaDownloader(unittest.TestCase):
    def test_clean_and_detect_platform(self):
        self.assertEqual(clean_input_url("  youtu.be/abc  "), "https://youtu.be/abc")
        self.assertEqual(detect_platform("https://www.youtube.com/watch?v=123"), "YouTube")
        self.assertEqual(detect_platform("https://www.facebook.com/share/r/abc/"), "Facebook")
        self.assertEqual(detect_platform("https://www.instagram.com/share/reel/abc/"), "Instagram")
        self.assertEqual(detect_platform("https://www.threads.net/@user/post/123"), "Threads")
        self.assertEqual(detect_platform("https://www.threads.com/@user/post/123"), "Threads")
        self.assertEqual(detect_platform("https://x.com/user/status/123"), "X (Twitter)")
        self.assertEqual(detect_platform("https://www.reddit.com/r/pics/s/abc123"), "Reddit")

    def test_is_share_or_short_url(self):
        self.assertTrue(is_share_or_short_url("https://www.facebook.com/share/r/12345/"))
        self.assertTrue(is_share_or_short_url("https://www.facebook.com/share/v/12345/"))
        self.assertTrue(is_share_or_short_url("https://www.facebook.com/share/p/12345/"))
        self.assertTrue(is_share_or_short_url("https://www.instagram.com/share/reel/12345/"))
        self.assertTrue(is_share_or_short_url("https://www.threads.net/share/12345/"))
        self.assertTrue(is_share_or_short_url("https://www.reddit.com/r/videos/s/xyz789"))
        self.assertTrue(is_share_or_short_url("https://fb.watch/abc123/"))
        self.assertTrue(is_share_or_short_url("https://t.co/xyz"))
        self.assertFalse(is_share_or_short_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertFalse(is_share_or_short_url("https://x.com/user/status/12345"))

    def test_strip_tracking_params_preserves_video_id(self):
        yt = "https://www.youtube.com/watch?v=abc123&si=track999&utm_source=share"
        self.assertEqual(strip_tracking_params(yt), "https://www.youtube.com/watch?v=abc123")

        ig = "https://www.instagram.com/reel/CODE/?igsh=abc123"
        self.assertEqual(strip_tracking_params(ig), "https://www.instagram.com/reel/CODE/")

    def test_resolve_share_link_via_redirect(self):
        dummy = _DummyResp("https://www.instagram.com/reel/Cxyz123/?igsh=tracking")
        with patch("services.media_downloader.httpx.Client", return_value=_DummyClient(dummy)):
            resolved = resolve_media_url("https://www.instagram.com/share/reel/abc123/")
        self.assertEqual(resolved, "https://www.instagram.com/reel/Cxyz123/")

    def test_resolve_share_link_via_html_og_url(self):
        html_body = '<html><head><meta property="og:url" content="https://www.facebook.com/reel/987654321/" /></head></html>'
        dummy = _DummyResp("https://www.facebook.com/share/r/abc123/", text=html_body)
        with patch("services.media_downloader.httpx.Client", return_value=_DummyClient(dummy)):
            resolved = resolve_media_url("https://www.facebook.com/share/r/abc123/")
        self.assertEqual(resolved, "https://www.facebook.com/reel/987654321/")

    def test_mirror_domain_normalization(self):
        self.assertEqual(
            resolve_media_url("https://fxtwitter.com/user/status/123?s=20"),
            "https://x.com/user/status/123",
        )
        self.assertEqual(
            resolve_media_url("https://ddinstagram.com/p/ABC/?igsh=123"),
            "https://www.instagram.com/p/ABC/",
        )

    def test_extract_threads_video_and_image_from_html(self):
        video_html = (
            '<meta property="og:title" content="Cool Thread" />'
            '<meta property="og:video" content="https://cdn.threads.net/video.mp4?a=1&amp;b=2" />'
        )
        media_url, title, is_video = _extract_media_from_html(video_html)
        self.assertTrue(is_video)
        self.assertEqual(title, "Cool Thread")
        self.assertEqual(media_url, "https://cdn.threads.net/video.mp4?a=1&b=2")

        img_html = (
            '<meta property="og:title" content="Photo Thread" />'
            '<meta property="og:image" content="https://cdn.threads.net/photo.jpg" />'
        )
        media_url2, title2, is_video2 = _extract_media_from_html(img_html)
        self.assertFalse(is_video2)
        self.assertEqual(title2, "Photo Thread")
        self.assertEqual(media_url2, "https://cdn.threads.net/photo.jpg")

    def test_download_media_ytdlp_options(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = os.path.join(tmpdir, "sample.mp4")
            with open(out_file, "wb") as f:
                f.write(b"data")

            mock_ydl = MagicMock()
            mock_ydl.extract_info.return_value = {
                "title": "Sample Video",
                "requested_downloads": [{"filepath": out_file}],
            }
            mock_ydl.__enter__.return_value = mock_ydl
            mock_ydl.__exit__.return_value = False

            captured_opts = {}

            def _ydl_factory(opts):
                captured_opts.update(opts)
                return mock_ydl

            with patch("yt_dlp.YoutubeDL", side_effect=_ydl_factory):
                res = download_media(
                    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    output_dir=tmpdir,
                    format_key="mp3",
                    cookies_browser="Chrome",
                )

            self.assertTrue(res.success)
            self.assertEqual(res.platform, "YouTube")
            self.assertEqual(res.title, "Sample Video")
            self.assertEqual(captured_opts.get("cookiesfrombrowser"), ("chrome",))
            self.assertEqual(captured_opts["postprocessors"][0]["preferredcodec"], "mp3")

    def test_download_tab_widget_smoke(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from ui.components.download_tab import MediaDownloaderTab

        app = QApplication.instance() or QApplication([])
        tab = MediaDownloaderTab()
        tab.url_input.setText("https://www.reddit.com/r/pics/s/abc123")
        self.assertIn("Reddit", tab.platform_lbl.text())
        tab.deleteLater()
        app.processEvents()

    def test_tool_router_download_media_from_clipboard(self):
        from engine.tool_router import ToolRouter
        from engine.tool_schemas import TOOL_SCHEMAS
        from engine.tool_tiers import TIER_1, get_tool_tier
        from services.media_downloader import ExtractedMediaItem, ExtractionResult

        names = [t["function"]["name"] for t in TOOL_SCHEMAS]
        self.assertIn("download_media", names)
        self.assertEqual(get_tool_tier("download_media", {}), TIER_1)

        router = ToolRouter(app_index={})
        fake_res = ExtractionResult(
            success=True,
            platform="Instagram",
            original_url="https://www.instagram.com/p/ABC/",
            resolved_url="https://www.instagram.com/p/ABC/",
            title="Carousel",
            items=[
                ExtractedMediaItem(url="https://cdn.example.com/img1.jpg", is_video=False, index=1, width=1080, height=1080),
                ExtractedMediaItem(url="https://cdn.example.com/img2.jpg", is_video=False, index=2, width=1080, height=1080),
            ],
        )

        with patch(
            "engine.tools.system_control.SystemControl.clipboard_read",
            return_value="Check this out https://www.instagram.com/p/ABC/",
        ), patch("services.media_downloader.extract_media_items", return_value=fake_res) as mock_ext:
            out = router.execute_tool_call("download_media", {"url": "clipboard"})

        self.assertIn("Extracted 2 item(s) from Instagram", out)
        self.assertIsNotNone(router.last_extracted_media)
        self.assertEqual(len(router.last_extracted_media["items"]), 2)
        self.assertEqual(mock_ext.call_args[0][0], "https://www.instagram.com/p/ABC/")

    def test_chat_input_shift_enter_newline_vs_enter_send(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtWidgets import QApplication
        from ui.main_window import ChatInputEdit

        app = QApplication.instance() or QApplication([])
        edit = ChatInputEdit()
        sent = []
        edit.returnPressed.connect(lambda: sent.append(edit.text()))

        shift_enter = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier, "\r"
        )
        edit.keyPressEvent(shift_enter)
        self.assertEqual(sent, [])
        self.assertIn("\n", edit.text())

        plain_enter = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r"
        )
        edit.keyPressEvent(plain_enter)
        self.assertEqual(len(sent), 1)
        edit.deleteLater()
        app.processEvents()

    def test_media_auth_credentials_and_cookies_persistence(self):
        from pathlib import Path
        from services import media_auth

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch.object(media_auth, "BASE_STATE_DIR", tmp_path),
                patch.object(media_auth, "CREDENTIALS_PATH", tmp_path / "creds.json"),
                patch.object(media_auth, "COOKIES_TXT_PATH", tmp_path / "cookies.txt"),
            ):
                media_auth.save_media_credentials(
                    {"meta": {"username": "alice", "password": "secret"}}
                )
                loaded = media_auth.load_media_credentials()
                self.assertEqual(loaded["meta"]["username"], "alice")
                self.assertEqual(loaded["meta"]["password"], "secret")

                cnt = media_auth._write_netscape_cookies(
                    [{"domain": ".threads.com", "path": "/", "secure": True, "name": "sid", "value": "xyz"}]
                )
                self.assertEqual(cnt, 1)
                self.assertEqual(media_auth.count_cached_cookies(), 1)
                self.assertIsNotNone(media_auth.get_cookies_file())

    def test_memory_store_pin_rename_move_delete_session(self):
        from utils.memory_store import MemoryStore

        store = MemoryStore(":memory:")
        s1 = store.create_session("First Chat")
        store.add_message("user", "hello", session_id=s1)
        s2 = store.create_session("Second Chat")
        store.add_message("user", "world", session_id=s2)

        # Pin s1 -> s1 should sort before s2
        store.set_session_pinned(s1, True)
        sessions = store.list_sessions()
        self.assertEqual(sessions[0]["id"], s1)
        self.assertTrue(sessions[0]["pinned"])

        # Rename & move to project
        store.update_session_title(s1, "Renamed Chat")
        store.set_session_workspace(s1, "d:/Project/Luna")
        sessions = store.list_sessions()
        self.assertEqual(sessions[0]["title"], "Renamed Chat")
        self.assertTrue(sessions[0]["workspace_path"].lower().endswith("luna"))

        # Delete
        store.delete_session(s1)
        remaining = [s["id"] for s in store.list_sessions()]
        self.assertEqual(remaining, [s2])


if __name__ == "__main__":
    unittest.main()
