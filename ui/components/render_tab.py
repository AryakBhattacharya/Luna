import os
import subprocess
from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from services.video_assembler import (
    EXPORT_RESOLUTIONS,
    TRANSITION_TYPES,
    RenderConfig,
    RenderResult,
    validate_render,
)
from services.video_studio_store import VideoStudioStore
from ui.worker import RenderWorker


class RenderTab(QWidget):
    """Automated FFmpeg assembly and export tab for Luna Video Studio."""

    status_changed = pyqtSignal(str)

    def __init__(self, store: VideoStudioStore, parent=None):
        super().__init__(parent)
        self.store = store
        self._current_project_id: str | None = None
        self._worker: RenderWorker | None = None
        self._current_output_path: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(10)

        # Top Bar: Project + Readiness Summary
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        top_bar.addWidget(QLabel("Project:"))
        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(200)
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        top_bar.addWidget(self.project_combo)

        self.summary_lbl = QLabel("0/0 clips ready")
        self.summary_lbl.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        top_bar.addWidget(self.summary_lbl)
        top_bar.addStretch()

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondaryBtn")
        refresh_btn.clicked.connect(lambda: self.refresh_projects())
        top_bar.addWidget(refresh_btn)
        root.addLayout(top_bar)

        # Export Settings Card
        cfg_card = QFrame()
        cfg_card.setObjectName("downloadCard")
        c_layout = QVBoxLayout(cfg_card)
        c_layout.setContentsMargins(12, 12, 12, 12)
        c_layout.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("Resolution:"))
        self.res_combo = QComboBox()
        for label in EXPORT_RESOLUTIONS:
            self.res_combo.addItem(label)
        self.res_combo.currentTextChanged.connect(self._on_res_changed)
        row1.addWidget(self.res_combo)

        self.w_spin = QSpinBox()
        self.w_spin.setRange(256, 3840)
        self.w_spin.setSingleStep(16)
        self.w_spin.setValue(1280)
        self.w_spin.setEnabled(False)
        row1.addWidget(self.w_spin)

        row1.addWidget(QLabel("×"))
        self.h_spin = QSpinBox()
        self.h_spin.setRange(256, 3840)
        self.h_spin.setSingleStep(16)
        self.h_spin.setValue(720)
        self.h_spin.setEnabled(False)
        row1.addWidget(self.h_spin)

        row1.addWidget(QLabel("FPS:"))
        self.fps_combo = QComboBox()
        for f in (24, 30, 60):
            self.fps_combo.addItem(str(f), f)
        self.fps_combo.setCurrentText("24")
        row1.addWidget(self.fps_combo)

        row1.addWidget(QLabel("Codec:"))
        self.codec_combo = QComboBox()
        self.codec_combo.addItem("H.264 (MP4)", "libx264")
        self.codec_combo.addItem("H.265 (HEVC)", "libx265")
        row1.addWidget(self.codec_combo)
        c_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("Audio:"))
        self.bitrate_combo = QComboBox()
        for b in ("128k", "192k", "320k"):
            self.bitrate_combo.addItem(b, b)
        self.bitrate_combo.setCurrentText("192k")
        row2.addWidget(self.bitrate_combo)

        row2.addWidget(QLabel("Transition:"))
        self.trans_combo = QComboBox()
        for label, key in TRANSITION_TYPES.items():
            self.trans_combo.addItem(label, key)
        self.trans_combo.setCurrentText("Crossfade")
        row2.addWidget(self.trans_combo)

        self.trans_dur_spin = QDoubleSpinBox()
        self.trans_dur_spin.setRange(0.2, 1.5)
        self.trans_dur_spin.setSingleStep(0.1)
        self.trans_dur_spin.setValue(0.5)
        self.trans_dur_spin.setSuffix("s")
        row2.addWidget(self.trans_dur_spin)

        self.subs_chk = QCheckBox("Burn Subtitles")
        row2.addWidget(self.subs_chk)
        row2.addStretch()

        self.render_btn = QPushButton("Render Final Video")
        self.render_btn.setObjectName("sendBtn")
        self.render_btn.clicked.connect(lambda: self._start_render(include_audio=True, audio_only=False))
        row2.addWidget(self.render_btn)

        self.silent_btn = QPushButton("Silent MP4")
        self.silent_btn.setObjectName("secondaryBtn")
        self.silent_btn.clicked.connect(lambda: self._start_render(include_audio=False, audio_only=False))
        row2.addWidget(self.silent_btn)

        self.audio_only_btn = QPushButton("Audio Only")
        self.audio_only_btn.setObjectName("secondaryBtn")
        self.audio_only_btn.clicked.connect(lambda: self._start_render(include_audio=True, audio_only=True))
        row2.addWidget(self.audio_only_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_render)
        row2.addWidget(self.cancel_btn)
        c_layout.addLayout(row2)

        out_row = QHBoxLayout()
        out_row.setSpacing(8)
        out_row.addWidget(QLabel("Output:"))
        self.out_input = QLineEdit()
        self.out_input.setObjectName("urlInput")
        self.out_input.setPlaceholderText("Auto (project exports/final_video.mp4)")
        out_row.addWidget(self.out_input, 1)

        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.clicked.connect(self._browse_output)
        out_row.addWidget(browse_btn)
        c_layout.addLayout(out_row)

        root.addWidget(cfg_card)

        # Status + Progress
        self.status_label = QLabel("Ready to assemble project.")
        self.status_label.setStyleSheet("color: #9CA3AF; font-size: 9pt;")
        root.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        root.addWidget(self.progress_bar)

        # Final Video Preview Player
        pv_card = QFrame()
        pv_card.setObjectName("downloadCard")
        pv_layout = QVBoxLayout(pv_card)
        pv_layout.setContentsMargins(12, 12, 12, 12)
        pv_layout.setSpacing(8)

        self.video_widget = QVideoWidget()
        self.video_widget.setMinimumHeight(230)
        self.video_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.video_widget.setStyleSheet("background-color: #111827; border: 1px solid #374151; border-radius: 8px;")
        pv_layout.addWidget(self.video_widget, 1)

        self.audio_output = QAudioOutput(self)
        self.media_player = QMediaPlayer(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)
        self.media_player.playbackStateChanged.connect(self._on_playback_changed)

        pv_btns = QHBoxLayout()
        pv_btns.setSpacing(10)
        pv_btns.addStretch()

        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.setEnabled(False)
        self.play_btn.clicked.connect(self._toggle_playback)
        pv_btns.addWidget(self.play_btn)

        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("secondaryBtn")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_file)
        pv_btns.addWidget(self.open_btn)

        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setObjectName("secondaryBtn")
        self.folder_btn.setEnabled(False)
        self.folder_btn.clicked.connect(self._open_folder)
        pv_btns.addWidget(self.folder_btn)

        pv_btns.addStretch()
        pv_layout.addLayout(pv_btns)
        root.addWidget(pv_card, 1)

        self.refresh_projects()

    def refresh_projects(self, select_project_id: str | None = None):
        target = select_project_id or self._current_project_id
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for p in self.store.list_projects():
            self.project_combo.addItem(p.name, p.id)
        if target:
            idx = self.project_combo.findData(target)
            if idx >= 0:
                self.project_combo.setCurrentIndex(idx)
        self.project_combo.blockSignals(False)
        self._current_project_id = self.project_combo.currentData()
        self._update_summary()

    def _on_project_changed(self):
        self._current_project_id = self.project_combo.currentData()
        self._update_summary()

    def _update_summary(self):
        if not self._current_project_id:
            self.summary_lbl.setText("No project selected")
            return
        proj = self.store.get_project(self._current_project_id)
        scenes = self.store.list_scenes(self._current_project_id)
        clips = sum(1 for s in scenes if s.generated_video_path and os.path.exists(s.generated_video_path))
        vos = sum(1 for s in scenes if s.narration_enabled and s.narration_audio_path and os.path.exists(s.narration_audio_path))
        self.summary_lbl.setText(f"{clips}/{len(scenes)} video clips · {vos}/{len(scenes)} voiceovers")

        if proj and proj.final_video_path and os.path.exists(proj.final_video_path):
            self._set_preview_file(proj.final_video_path)

    def _on_res_changed(self, text: str):
        w, h = EXPORT_RESOLUTIONS.get(text, (1280, 720))
        is_custom = w == 0
        self.w_spin.setEnabled(is_custom)
        self.h_spin.setEnabled(is_custom)
        if not is_custom:
            self.w_spin.setValue(w)
            self.h_spin.setValue(h)

    def _browse_output(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Final Video", "", "MP4 Video (*.mp4);;MP3 Audio (*.mp3)")
        if path:
            self.out_input.setText(path)

    def _start_render(self, include_audio: bool, audio_only: bool):
        if not self._current_project_id:
            self.status_label.setText("Select a project first.")
            return
        if self._worker and self._worker.isRunning():
            return

        cfg = RenderConfig(
            width=self.w_spin.value(),
            height=self.h_spin.value(),
            fps=self.fps_combo.currentData(),
            codec=self.codec_combo.currentData(),
            audio_bitrate=self.bitrate_combo.currentData(),
            transition=self.trans_combo.currentData(),
            transition_duration=self.trans_dur_spin.value(),
            burn_subtitles=self.subs_chk.isChecked(),
            include_audio=include_audio,
            audio_only=audio_only,
            output_path=self.out_input.text().strip(),
        )

        proj = self.store.get_project(self._current_project_id)
        scenes = self.store.list_scenes(self._current_project_id)
        errors = validate_render(proj, scenes, cfg)
        if errors:
            msg = "\n".join(f"• {e}" for e in errors[:6])
            self.status_label.setText(errors[0])
            QMessageBox.warning(self, "Render Validation Failed", msg)
            return

        self.media_player.stop()
        self._set_busy(True)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting FFmpeg render...")

        self._worker = RenderWorker(self._current_project_id, cfg)
        self._worker.status_updated.connect(self._on_status)
        self._worker.progress_updated.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _set_busy(self, busy: bool):
        self.render_btn.setEnabled(not busy)
        self.silent_btn.setEnabled(not busy)
        self.audio_only_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)

    def _cancel_render(self):
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self.status_label.setText("Cancelling render...")

    def _on_status(self, msg: str):
        self.status_label.setText(msg)
        self.status_changed.emit(msg)

    def _on_progress(self, pct: int, eta_sec: int):
        self.progress_bar.setValue(pct)
        eta_str = f" (~{eta_sec}s left)" if eta_sec > 0 else ""
        self.status_label.setText(f"Rendering: {pct}%{eta_str}")

    def _on_finished(self, res: RenderResult):
        self._set_busy(False)
        self.progress_bar.setValue(100 if res.success else 0)
        if res.success and res.output_path and os.path.exists(res.output_path):
            self._set_preview_file(res.output_path)
            self.status_label.setText(f"Rendered ({res.duration:.1f}s): {res.output_path}")
            self.status_changed.emit("Render Complete")
        else:
            self.status_label.setText(res.error or "Render failed.")
            self.status_changed.emit("Render Failed")

    def _set_preview_file(self, path: str):
        self._current_output_path = path
        self.media_player.setSource(QUrl.fromLocalFile(path))
        self.play_btn.setEnabled(True)
        self.open_btn.setEnabled(True)
        self.folder_btn.setEnabled(True)

    def _toggle_playback(self):
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            self.media_player.play()

    def _on_playback_changed(self, state):
        self.play_btn.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")

    def _open_file(self):
        if self._current_output_path and os.path.exists(self._current_output_path):
            os.startfile(self._current_output_path)

    def _open_folder(self):
        if self._current_output_path and os.path.exists(self._current_output_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._current_output_path)])
