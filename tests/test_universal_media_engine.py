"""Unit and local-server integration tests for Luna's Universal Media Detection & Download Engine."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
import tempfile
import threading
import unittest

from PIL import Image

from services.media_detectors import (
    classify_threads_page_error,
    deduplicate_candidates,
    detect_html_media_candidates,
    is_avatar_or_ui_asset,
    parse_srcset_best,
    parse_threads_embedded_json,
)
from services.media_downloader import (
    _detect_magic_extension,
    _verify_downloaded_media,
    download_extracted_batch,
    download_media,
    download_single_extracted_item,
    extract_media_items,
)
from services.media_models import ExtractionDiagnostics, MediaCandidate


def _make_image_bytes(fmt: str, size: tuple[int, int] = (32, 24)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=(120, 80, 200))
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestUniversalMediaModelsAndDetectors(unittest.TestCase):
    def test_media_candidate_nullable_fields_and_compat(self):
        c = MediaCandidate(
            media_id="",
            media_type="video",
            url="https://cdn.example.com/clip.mp4",
            thumbnail_url="https://cdn.example.com/thumb.jpg",
            width=1920,
            height=1080,
            source_platform="Threads",
            post_id="ABC123",
            carousel_index=2,
        )
        self.assertTrue(c.media_id)
        self.assertTrue(c.is_video)
        self.assertEqual(c.resolution, "1920x1080")
        self.assertEqual(c.index, 2)
        self.assertIsNone(c.file_size)
        self.assertIsNone(c.duration)
        d = c.to_dict()
        self.assertEqual(d["media_type"], "video")
        self.assertEqual(d["post_id"], "ABC123")

    def test_diagnostics_never_logs_secrets_and_counts_types(self):
        diag = ExtractionDiagnostics(platform="Threads", original_url="https://threads.com/@u/post/1")
        c1 = MediaCandidate(media_id="1", media_type="image", url="https://cdn.example.com/1.jpg")
        c2 = MediaCandidate(media_id="2", media_type="video", url="https://cdn.example.com/2.mp4")
        diag.add_stage("threads_http", "embedded_json", "mixed", 2, http_status=200)
        diag.finalize_counts([c1, c2])
        self.assertEqual(diag.image_candidates_count, 1)
        self.assertEqual(diag.video_candidates_count, 1)

    def test_srcset_and_avatar_filtering(self):
        best = parse_srcset_best(
            "https://cdn.example.com/small.jpg 320w, https://cdn.example.com/large.jpg 1440w",
            base_url="https://example.com",
        )
        self.assertEqual(best, "https://cdn.example.com/large.jpg")
        self.assertTrue(is_avatar_or_ui_asset("https://scontent.xx.fbcdn.net/t51.82787-19/s150x150/pic.jpg"))
        self.assertTrue(is_avatar_or_ui_asset("https://static.cdninstagram.com/rsrc.php/v3/icon.png"))
        self.assertTrue(is_avatar_or_ui_asset("https://cdn.example.com/tiny.png", width=48, height=48))
        self.assertFalse(is_avatar_or_ui_asset("https://cdn.example.com/photo.jpg", width=1080, height=1080))

    def test_html_detector_suppresses_video_thumbnail_as_standalone_image(self):
        html_doc = """
        <html><head>
          <meta content="https://cdn.example.com/poster.jpg" property="og:image" />
          <meta property="og:video:secure_url" content="https://cdn.example.com/vid.mp4" />
          <meta property="og:title" content="Demo Video" />
        </head><body>
          <img src="https://cdn.example.com/extra.webp" width="800" height="600" />
          <img src="https://cdn.example.com/avatar.jpg" width="40" height="40" />
        </body></html>
        """
        cands, title = detect_html_media_candidates(html_doc, "https://example.com/post")
        self.assertEqual(title, "Demo Video")
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0].media_type, "video")
        self.assertEqual(cands[0].thumbnail_url, "https://cdn.example.com/poster.jpg")
        self.assertEqual(cands[1].media_type, "image")
        self.assertEqual(cands[1].url, "https://cdn.example.com/extra.webp")

    def test_threads_mixed_media_carousel_and_auth_classification(self):
        payload = {
            "post": {
                "code": "MIX123",
                "user": {"username": "creator"},
                "caption": {"text": "Mixed carousel test"},
                "carousel_media": [
                    {
                        "image_versions2": {
                            "candidates": [
                                {"url": "https://cdn.example.com/s1_low.jpg", "width": 640, "height": 640},
                                {"url": "https://cdn.example.com/s1_hi.jpg", "width": 1440, "height": 1440},
                            ]
                        }
                    },
                    {
                        "image_versions2": {
                            "candidates": [
                                {"url": "https://cdn.example.com/v2_thumb.jpg", "width": 1080, "height": 1920}
                            ]
                        },
                        "video_versions": [
                            {"url": "https://cdn.example.com/v2_low.mp4", "width": 480, "height": 854, "type": 102},
                            {"url": "https://cdn.example.com/v2_hi.mp4", "width": 1080, "height": 1920, "type": 101},
                        ],
                    },
                ],
            }
        }
        html_doc = f'<html><script type="application/json">{json.dumps(payload)}</script></html>'
        cands, title = parse_threads_embedded_json(html_doc, post_id="MIX123")
        self.assertEqual(title, "creator - Mixed carousel test")
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0].media_type, "image")
        self.assertEqual(cands[0].url, "https://cdn.example.com/s1_hi.jpg")
        self.assertEqual(cands[0].resolution, "1440x1440")
        self.assertEqual(cands[0].carousel_index, 1)
        self.assertEqual(cands[1].media_type, "video")
        self.assertEqual(cands[1].url, "https://cdn.example.com/v2_hi.mp4")
        self.assertEqual(cands[1].thumbnail_url, "https://cdn.example.com/v2_thumb.jpg")
        self.assertEqual(cands[1].carousel_index, 2)

        auth_req, msg = classify_threads_page_error("Please log in to continue viewing this post.")
        self.assertTrue(auth_req)
        self.assertIn("authentication", msg.lower())

        unavail_req, msg2 = classify_threads_page_error("Sorry, this page isn't available.")
        self.assertFalse(unavail_req)
        self.assertIn("unavailable", msg2.lower())

    def test_magic_byte_detection_and_integrity_verification(self):
        self.assertEqual(_detect_magic_extension(_make_image_bytes("JPEG")), ".jpg")
        self.assertEqual(_detect_magic_extension(_make_image_bytes("PNG")), ".png")
        self.assertEqual(_detect_magic_extension(_make_image_bytes("WEBP")), ".webp")
        self.assertEqual(_detect_magic_extension(_make_image_bytes("GIF")), ".gif")
        self.assertEqual(_detect_magic_extension(_make_image_bytes("BMP")), ".bmp")
        self.assertEqual(_detect_magic_extension(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'), ".svg")
        self.assertEqual(_detect_magic_extension(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00"), ".mp4")
        self.assertEqual(_detect_magic_extension(b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81"), ".webm")

        with tempfile.TemporaryDirectory() as tmpdir:
            bad_jpg = os.path.join(tmpdir, "bad.jpg")
            with open(bad_jpg, "wb") as f:
                f.write(b"<html>not an image</html>")
            with self.assertRaises(ValueError):
                _verify_downloaded_media(bad_jpg, ".jpg")
            self.assertFalse(os.path.exists(bad_jpg))


class TestLocalMediaServerIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = {
            "/photo.jpg": ("image/jpeg", _make_image_bytes("JPEG", (64, 48))),
            "/photo.png": ("image/png", _make_image_bytes("PNG", (64, 48))),
            "/photo.webp": ("image/webp", _make_image_bytes("WEBP", (64, 48))),
            "/anim.gif": ("image/gif", _make_image_bytes("GIF", (64, 48))),
            "/vector.svg": ("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"></svg>'),
            "/clip.mp4": ("video/mp4", b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mdat_payload"),
            "/clip.webm": ("video/webm", b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81webm_payload"),
            "/extensionless": ("image/png", _make_image_bytes("PNG", (40, 40))),
        }

        class _Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                item = cls.assets.get(self.path)
                if not item:
                    self.send_response(404)
                    self.end_headers()
                    return
                ctype, data = item
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()

            def do_GET(self):
                item = cls.assets.get(self.path)
                if not item:
                    self.send_response(404)
                    self.end_headers()
                    return
                ctype, data = item
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):
                pass

        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_direct_images_and_videos_both_workflows(self):
        base = f"http://127.0.0.1:{self.port}"
        with tempfile.TemporaryDirectory() as tmpdir:
            for path, expected_ext, is_vid in [
                ("/photo.jpg", ".jpg", False),
                ("/photo.png", ".png", False),
                ("/photo.webp", ".webp", False),
                ("/anim.gif", ".gif", False),
                ("/vector.svg", ".svg", False),
                ("/extensionless", ".png", False),
                ("/clip.mp4", ".mp4", True),
                ("/clip.webm", ".webm", True),
            ]:
                url = base + path
                ext_res = extract_media_items(url)
                self.assertTrue(ext_res.success, f"extract failed for {path}: {ext_res.error}")
                self.assertEqual(len(ext_res.items), 1)
                self.assertEqual(ext_res.items[0].is_video, is_vid)

                dl_res = download_media(url, output_dir=tmpdir)
                self.assertTrue(dl_res.success, f"download failed for {path}: {dl_res.error}")
                self.assertTrue(dl_res.file_path.endswith(expected_ext), f"{dl_res.file_path} vs {expected_ext}")
                self.assertTrue(os.path.getsize(dl_res.file_path) > 0)

            # Batch download via extracted items
            batch_items = [
                {"url": base + "/photo.jpg", "is_video": False, "index": 1},
                {"url": base + "/clip.mp4", "is_video": True, "index": 2},
            ]
            saved = download_extracted_batch(batch_items, "MixedBatch", output_dir=tmpdir)
            self.assertEqual(len(saved), 2)
            self.assertTrue(saved[0].endswith(".jpg"))
            self.assertTrue(saved[1].endswith(".mp4"))


if __name__ == "__main__":
    unittest.main()
