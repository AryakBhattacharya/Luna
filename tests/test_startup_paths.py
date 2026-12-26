import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.generation_logger import GenerationLogger
from services.media_job_store import MediaJob, MediaJobStore
from services.video_studio_store import VideoStudioStore, resolve_studio_db_path


class TestStartupPaths(unittest.TestCase):
    def test_resolve_studio_db_path_frozen_uses_localappdata_not_cwd(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_local = Path(tmpdir) / "LocalAppData"
            with patch("utils.paths.is_frozen", return_value=True), \
                 patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
                resolved = Path(resolve_studio_db_path(os.path.join("core", "state", "video_studio.db")))
                expected = fake_local / "Luna" / "core" / "state" / "video_studio.db"
                self.assertEqual(resolved, expected)
                self.assertTrue(resolved.is_absolute())

    def test_stores_initialize_from_system32_cwd_without_writing_to_cwd(self):
        sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        if not sys32.is_dir():
            self.skipTest("System32 not available")

        orig_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_local = Path(tmpdir) / "LocalAppData"
            proj_root = Path(tmpdir) / "Projects"
            try:
                os.chdir(str(sys32))
                with patch("utils.paths.is_frozen", return_value=True), \
                     patch.dict(os.environ, {"LOCALAPPDATA": str(fake_local)}):
                    rel_db = os.path.join("core", "state", "video_studio.db")
                    job_store = MediaJobStore(db_path=rel_db)
                    studio_store = VideoStudioStore(db_path=rel_db, projects_root=str(proj_root))
                    gen_logger = GenerationLogger(db_path=rel_db)

                    expected_db = fake_local / "Luna" / "core" / "state" / "video_studio.db"
                    self.assertEqual(Path(job_store.db_path), expected_db)
                    self.assertEqual(Path(studio_store.db_path), expected_db)
                    self.assertEqual(Path(gen_logger.db_path), expected_db)
                    self.assertTrue(expected_db.is_file())
                    self.assertFalse((sys32 / "core").exists())

                    # Verify media job persistence works in resolved DB
                    job = job_store.create_job(
                        job_type="image_gen",
                        title="Startup Persistence Test",
                        user_request="test prompt",
                    )
                    loaded = job_store.get_job(job.job_id)
                    self.assertIsNotNone(loaded)
                    self.assertEqual(loaded.title, "Startup Persistence Test")
            finally:
                os.chdir(orig_cwd)

    def test_directory_permission_error_is_not_swallowed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "blocked" / "video_studio.db"
            with patch("services.media_job_store.os.makedirs", side_effect=PermissionError("Access denied")):
                with self.assertRaises(PermissionError):
                    MediaJobStore(db_path=str(target))


if __name__ == "__main__":
    unittest.main()
