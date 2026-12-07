# PyInstaller runtime hook: load torch before pyi_rth_pyqt6 imports PyQt6.QtCore
# to avoid c10.dll WinError 1114 / access violation on Windows.
import os

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

try:
    import torch  # noqa: F401
except Exception:
    pass
