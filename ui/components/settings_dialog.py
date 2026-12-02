import json
from pathlib import Path
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QComboBox,
    QDialogButtonBox, QLabel
)
import sounddevice as sd


CONVERSATION_MODELS = [
    "huihui_ai/qwen2.5-abliterate:7b",
    "dolphin-llama3:8b",
    "huihui_ai/qwen2.5-abliterate:3b",
]


class SettingsDialog(QDialog):
    """
    In-app settings for TTS voice (custom .wav samples),
    microphone device, and conversation LLM.
    """

    def __init__(self, current_voice: str, current_device, use_cloning: bool = True, voice_sample: str = "audio/voices/Starling.wav", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Luna Settings")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        # Voice selector (local audio/voices/*.wav samples)
        self.voice_combo = QComboBox()
        voices_dir = Path("audio/voices")
        if voices_dir.exists():
            for wav in sorted(voices_dir.glob("*.wav")):
                self.voice_combo.addItem(f"Clone: {wav.stem} ({wav.name})", f"clone:{wav.as_posix()}")

        target_data = f"clone:{Path(voice_sample).as_posix()}" if voice_sample else ""
        idx = self.voice_combo.findData(target_data)
        if idx >= 0:
            self.voice_combo.setCurrentIndex(idx)
        form.addRow(QLabel("TTS Voice:"), self.voice_combo)

        # Microphone selector
        self.mic_combo = QComboBox()
        self.mic_combo.addItem("System Default", None)
        try:
            for dev_idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0:
                    self.mic_combo.addItem(f"{dev_idx}: {dev['name']}", dev_idx)
        except Exception:
            pass
        if current_device is not None:
            pos = self.mic_combo.findData(current_device)
            if pos >= 0:
                self.mic_combo.setCurrentIndex(pos)
        form.addRow(QLabel("Microphone:"), self.mic_combo)

        # Conversation model selector
        self.model_combo = QComboBox()
        self.model_combo.addItems(CONVERSATION_MODELS)
        cfg_path = Path("config/model_config.json")
        if cfg_path.exists():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                cur_mod = cfg.get("routing", {}).get("conversation", {}).get("model", "")
                if cur_mod and cur_mod not in CONVERSATION_MODELS:
                    self.model_combo.addItem(cur_mod)
                if cur_mod:
                    self.model_combo.setCurrentText(cur_mod)
            except Exception:
                pass
        form.addRow(QLabel("Conversation Model:"), self.model_combo)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_values(self) -> dict:
        return {
            "voice_choice": self.voice_combo.currentData(),
            "device": self.mic_combo.currentData(),
            "conversation_model": self.model_combo.currentText(),
        }
