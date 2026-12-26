import os
import unittest
from pathlib import Path
from unittest.mock import patch

from services.model_manager import (
    get_kokoro_dir,
    get_magnitude_model_status,
    resolve_existing_xtts_dir,
)


class TestLocalFirstGaps(unittest.TestCase):
    def test_gap1_reuses_existing_kokoro_and_xtts_models(self):
        # Kokoro: if F:\Luna Models\Kokoro exists on this PC, get_kokoro_dir() must reuse it
        if Path(r"F:\Luna Models\Kokoro\kokoro-v1.0.onnx").is_file():
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LUNA_KOKORO_DIR", None)
                self.assertEqual(get_kokoro_dir(), Path(r"F:\Luna Models\Kokoro"))

        # XTTS: must discover existing Hugging Face Hub snapshot without downloading
        xtts_dir = resolve_existing_xtts_dir()
        if xtts_dir is not None:
            self.assertTrue((xtts_dir / "model.pth").is_file())
            self.assertTrue((xtts_dir / "config.json").is_file())

    def test_gap2_magnitude_huihui_discovery_and_missing_fallback(self):
        st = get_magnitude_model_status()
        self.assertTrue(st["runtime_found"])
        # On developer PC with D:\magnitude\models, HuiHui 9B must be discovered
        if Path(r"D:\magnitude\models\hub\models--mradermacher--Huihui-Qwen3.5-9B-abliterated-GGUF").is_dir():
            self.assertTrue(st["model_installed"])

        # Missing runtime must report cleanly without crashing
        with patch("services.magnitude_lifecycle.find_magnitude_exe", return_value=None), \
             patch("services.magnitude_lifecycle.is_magnitude_running", return_value=False):
            st_missing = get_magnitude_model_status()
            self.assertFalse(st_missing["runtime_found"])
            self.assertFalse(st_missing["model_installed"])


if __name__ == "__main__":
    unittest.main()
