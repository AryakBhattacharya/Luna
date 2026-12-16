from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from audio.audio_telemetry import AudioAnalyzer
from ui.components.voice_orb import OrbState, VoiceOrbWidget


class VoiceStageWorkspace(QWidget):
    """
    Dedicated Voice Mode workspace featuring the central Luna Voice Orb,
    live captions, subtle audio telemetry, and clean voice controls.
    """

    talk_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    mute_toggled = pyqtSignal(bool)
    settings_requested = pyqtSignal()

    def __init__(self, audio_analyzer: AudioAnalyzer | None = None, embedded: bool = False, parent=None):
        super().__init__(parent)
        self._voice_output_enabled = True
        self._embedded = embedded

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 22)
        layout.setSpacing(14)

        # Header row: State pill + Active Voice Profile
        hdr = QHBoxLayout()
        hdr.setSpacing(10)

        self.state_pill = QLabel("Idle")
        self.state_pill.setObjectName("statusBadge")
        self.state_pill.setStyleSheet(
            "padding: 4px 12px; border-radius: 12px; font-weight: 600; font-size: 9pt;"
        )
        hdr.addWidget(self.state_pill)

        self.voice_profile_lbl = QLabel("Voice: Default")
        self.voice_profile_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
        hdr.addWidget(self.voice_profile_lbl)
        hdr.addStretch()

        self.voice_settings_btn = QPushButton("Voice Settings")
        self.voice_settings_btn.setObjectName("secondaryBtn")
        self.voice_settings_btn.clicked.connect(self.settings_requested.emit)
        hdr.addWidget(self.voice_settings_btn)
        layout.addLayout(hdr)

        # Central Luna Voice Orb
        self.orb = VoiceOrbWidget(audio_analyzer=audio_analyzer, parent=self)
        layout.addWidget(self.orb, 1)

        # Live Transcription & Speech Captions
        caption_card = QFrame()
        caption_card.setObjectName("composerBox")
        cap_l = QVBoxLayout(caption_card)
        cap_l.setContentsMargins(16, 12, 16, 12)
        cap_l.setSpacing(6)

        self.user_caption_lbl = QLabel("")
        self.user_caption_lbl.setWordWrap(True)
        self.user_caption_lbl.setStyleSheet("color: #A6A8BC; font-size: 9.5pt; background: transparent;")
        cap_l.addWidget(self.user_caption_lbl)

        self.luna_caption_lbl = QLabel("Tap Talk to start a voice conversation with Luna.")
        self.luna_caption_lbl.setWordWrap(True)
        self.luna_caption_lbl.setStyleSheet("font-size: 10.5pt; font-weight: 500; background: transparent;")
        cap_l.addWidget(self.luna_caption_lbl)
        layout.addWidget(caption_card)

        # Subtle Audio Activity Indicator
        meter_row = QHBoxLayout()
        meter_row.setSpacing(8)
        meter_lbl = QLabel("Audio")
        meter_lbl.setStyleSheet("color: #A6A8BC; font-size: 8.5pt; background: transparent;")
        meter_row.addWidget(meter_lbl)

        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(5)
        meter_row.addWidget(self.level_bar, 1)
        layout.addLayout(meter_row)

        # Voice Controls (hidden when embedded above the chat composer bar)
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(12)
        ctrl_row.addStretch()

        self.talk_btn = QPushButton("🎙  Talk")
        self.talk_btn.setMinimumWidth(120)
        self.talk_btn.clicked.connect(self.talk_requested.emit)
        ctrl_row.addWidget(self.talk_btn)

        self.mute_btn = QPushButton("🔊 Voice On")
        self.mute_btn.setObjectName("secondaryBtn")
        self.mute_btn.setCheckable(True)
        self.mute_btn.setChecked(True)
        self.mute_btn.clicked.connect(self._on_mute_clicked)
        ctrl_row.addWidget(self.mute_btn)

        self.end_btn = QPushButton("■  End")
        self.end_btn.setObjectName("secondaryBtn")
        self.end_btn.clicked.connect(self.stop_requested.emit)
        ctrl_row.addWidget(self.end_btn)

        ctrl_row.addStretch()
        if not self._embedded:
            layout.addLayout(ctrl_row)

        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(60)
        self._meter_timer.timeout.connect(self._update_meter)

    def set_stage_active(self, active: bool) -> None:
        self.orb.set_active(active)
        if active:
            if not self._meter_timer.isActive():
                self._meter_timer.start()
        else:
            if self._meter_timer.isActive():
                self._meter_timer.stop()

    def set_voice_profile_name(self, name: str) -> None:
        self.voice_profile_lbl.setText(f"Voice: {name}")

    def set_orb_state(self, state: str, label: str = "") -> None:
        self.orb.set_state(state)
        self.state_pill.setText(label or state.title())

    def set_user_caption(self, text: str) -> None:
        self.user_caption_lbl.setText(f"You: {text}" if text else "")

    def set_luna_caption(self, text: str) -> None:
        self.luna_caption_lbl.setText(text or "")

    def append_luna_caption(self, delta: str) -> None:
        self.luna_caption_lbl.setText(self.luna_caption_lbl.text() + delta)

    def _on_mute_clicked(self, checked: bool) -> None:
        self._voice_output_enabled = checked
        self.mute_btn.setText("🔊 Voice On" if checked else "🔇 Voice Muted")
        self.mute_toggled.emit(checked)

    def _update_meter(self) -> None:
        if self.orb.audio_analyzer is not None:
            f = self.orb.audio_analyzer.snapshot()
            self.level_bar.setValue(int(min(100, f.rms * 100)))
        else:
            self.level_bar.setValue(0)
