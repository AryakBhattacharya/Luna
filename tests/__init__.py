# Load torch before PyQt6 on Windows to prevent c10.dll WinError 1114
# when faster_whisper / ctranslate2 tests run alongside PyQt6 UI tests.
import os

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
try:
    import torch  # noqa: F401
except Exception:
    pass
