import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services.magnitude_lifecycle import find_magnitude_exe
from services.model_manager import (
    compute_sha256,
    download_file_atomic,
    get_kokoro_dir,
    get_magnitude_model_status,
    get_models_root,
    get_xtts_dir,
)


class TestModelManager(unittest.TestCase):
    def test_managed_model_directories_respect_env_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LUNA_MODELS_DIR": tmpdir, "LUNA_KOKORO_DIR": str(Path(tmpdir) / "kokoro_custom")}, clear=False):
                os.environ.pop("TTS_HOME", None)
                self.assertEqual(get_models_root(), Path(tmpdir))
                self.assertEqual(get_kokoro_dir(), Path(tmpdir) / "kokoro_custom")
                self.assertEqual(get_xtts_dir(), Path(tmpdir) / "xtts")
                self.assertTrue(get_kokoro_dir().is_dir())
                self.assertTrue(get_xtts_dir().is_dir())

    def test_download_file_atomic_with_sha256_check(self):
        payload = b"ONNX_DUMMY_PAYLOAD_" * 100
        expected_hash = hashlib.sha256(payload).hexdigest()

        class _FakeStream:
            status_code = 200
            headers = {"content-length": str(len(payload))}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def raise_for_status(self):
                pass

            def iter_bytes(self, chunk_size=1024):
                yield payload

        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "kokoro-v1.0.onnx"
            with patch("services.model_manager.httpx.stream", return_value=_FakeStream()):
                out = download_file_atomic(
                    "https://example.invalid/model.onnx",
                    dest,
                    expected_sha256=expected_hash,
                    min_bytes=100,
                )
            self.assertEqual(out, dest)
            self.assertEqual(compute_sha256(dest), expected_hash)
            self.assertFalse(dest.with_suffix(".onnx.part").exists())

            # Hash mismatch must raise and clean up .part
            dest2 = Path(tmpdir) / "bad.onnx"
            with patch("services.model_manager.httpx.stream", return_value=_FakeStream()):
                with self.assertRaises(RuntimeError):
                    download_file_atomic(
                        "https://example.invalid/model.onnx",
                        dest2,
                        expected_sha256="0" * 64,
                        min_bytes=100,
                        max_retries=1,
                    )
            self.assertFalse(dest2.exists())

    def test_find_magnitude_exe_prefers_bundled_runtime(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_exe_dir = Path(tmpdir) / "LunaApp"
            bundled_mag = fake_exe_dir / "runtime" / "magnitude" / "magnitude.exe"
            bundled_mag.parent.mkdir(parents=True, exist_ok=True)
            bundled_mag.write_bytes(b"MZ")

            with patch("utils.paths.is_frozen", return_value=True), \
                 patch("sys.executable", str(fake_exe_dir / "Luna.exe")):
                found = find_magnitude_exe()
            self.assertEqual(Path(found), bundled_mag)

    def test_magnitude_model_status_missing_runtime(self):
        with patch("services.magnitude_lifecycle.find_magnitude_exe", return_value=None), \
             patch("services.magnitude_lifecycle.is_magnitude_running", return_value=False):
            st = get_magnitude_model_status()
            self.assertFalse(st["runtime_found"])
            self.assertFalse(st["model_installed"])


if __name__ == "__main__":
    unittest.main()
