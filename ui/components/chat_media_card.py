import os
import subprocess
from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from ui.components.video_surface import SafeVideoWidget
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from services.media_job_store import ACTIVE_JOB_STATES, MediaJob


class ChatMediaCard(QWidget):
    """Inline background-generation card & finished media preview inside Luna Chat."""

    cancel_requested = pyqtSignal(str)
    retry_requested = pyqtSignal(str)
    regenerate_requested = pyqtSignal(str)
    view_project_requested = pyqtSignal(str)

    def __init__(self, job: MediaJob, parent=None):
        super().__init__(parent)
        self.job = job
        self._media_path = ""
        self._media_player: QMediaPlayer | None = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)

        self.card = QFrame()
        self.card.setObjectName("downloadCard")
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.card.setMaximumWidth(640)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Header row
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.title_lbl = QLabel(job.title or "Media Generation")
        self.title_lbl.setStyleSheet("font-weight: 700; color: #F4F3FA;")
        self.title_lbl.setWordWrap(True)
        hdr.addWidget(self.title_lbl, 1)

        self.stage_badge = QLabel(job.stage)
        self.stage_badge.setObjectName("platformBadge")
        hdr.addWidget(self.stage_badge)
        layout.addLayout(hdr)

        self.info_lbl = QLabel("")
        self.info_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt;")
        self.info_lbl.setWordWrap(True)
        layout.addWidget(self.info_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)

        # Media Preview area (shown when COMPLETED)
        self.image_preview = QLabel()
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setVisible(False)
        self.image_preview.setStyleSheet("background-color: #0D101B; border-radius: 8px; padding: 4px;")
        layout.addWidget(self.image_preview)

        self.video_widget = SafeVideoWidget()
        self.video_widget.setMinimumHeight(220)
        self.video_widget.setVisible(False)
        self.video_widget.setStyleSheet("background-color: #0D101B; border-radius: 8px;")
        layout.addWidget(self.video_widget)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.play_btn = QPushButton("Play")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.setVisible(False)
        self.play_btn.clicked.connect(self._toggle_play)
        btn_row.addWidget(self.play_btn)

        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("secondaryBtn")
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_file)
        btn_row.addWidget(self.open_btn)

        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setObjectName("secondaryBtn")
        self.folder_btn.setVisible(False)
        self.folder_btn.clicked.connect(self._open_folder)
        btn_row.addWidget(self.folder_btn)

        self.view_proj_btn = QPushButton("View Project")
        self.view_proj_btn.setObjectName("secondaryBtn")
        self.view_proj_btn.clicked.connect(lambda: self.view_project_requested.emit(self.job.project_id))
        btn_row.addWidget(self.view_proj_btn)

        self.regen_btn = QPushButton("Regenerate")
        self.regen_btn.setObjectName("secondaryBtn")
        self.regen_btn.setVisible(False)
        self.regen_btn.clicked.connect(lambda: self.regenerate_requested.emit(self.job.job_id))
        btn_row.addWidget(self.regen_btn)

        self.retry_btn = QPushButton("Retry")
        self.retry_btn.setObjectName("sendBtn")
        self.retry_btn.setVisible(False)
        self.retry_btn.clicked.connect(lambda: self.retry_requested.emit(self.job.job_id))
        btn_row.addWidget(self.retry_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.clicked.connect(lambda: self.cancel_requested.emit(self.job.job_id))
        btn_row.addWidget(self.cancel_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)

        outer.addWidget(self.card)
        outer.addStretch()
        self.update_job(job)

    def update_job(self, job: MediaJob):
        self.job = job
        self.stage_badge.setText(job.stage)
        self.progress_bar.setValue(max(0, min(100, job.progress_pct)))
        self.view_proj_btn.setVisible(bool(job.project_id))

        is_active = job.stage in ACTIVE_JOB_STATES
        self.cancel_btn.setVisible(is_active)
        self.retry_btn.setVisible(job.stage in ("FAILED", "CANCELLED"))
        self.regen_btn.setVisible(job.stage == "COMPLETED")

        if is_active:
            scenes_txt = f" ({job.completed_scenes}/{job.total_scenes} scenes)" if job.total_scenes > 0 else ""
            self.info_lbl.setText(f"Running in background: {job.stage}{scenes_txt} · {job.progress_pct}%")
            self.progress_bar.setVisible(True)
        elif job.stage == "COMPLETED":
            self.progress_bar.setVisible(False)
            out = job.output_files[0] if job.output_files else ""
            self._media_path = out
            self.open_btn.setVisible(bool(out and os.path.exists(out)))
            self.folder_btn.setVisible(bool(out and os.path.exists(out)))

            if out and os.path.exists(out):
                if out.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                    pix = QPixmap(out).scaled(480, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    self.image_preview.setPixmap(pix)
                    self.image_preview.setVisible(True)
                    self.video_widget.setVisible(False)
                    self.play_btn.setVisible(False)
                    self.info_lbl.setText("Image ready.")
                else:
                    self.image_preview.setVisible(False)
                    self.video_widget.setVisible(True)
                    self.play_btn.setVisible(True)
                    if self._media_player is None:
                        self._audio_out = QAudioOutput(self)
                        self._media_player = QMediaPlayer(self)
                        self._media_player.setAudioOutput(self._audio_out)
                        self.video_widget.attach_player(self._media_player)
                        self._media_player.playbackStateChanged.connect(
                            lambda st: self.play_btn.setText("Pause" if st == QMediaPlayer.PlaybackState.PlayingState else "Play")
                        )
                    self._media_player.setSource(QUrl.fromLocalFile(out))
                    self.info_lbl.setText(f"Video ready: {os.path.basename(out)}")
        else:
            self.progress_bar.setVisible(False)
            self.info_lbl.setStyleSheet("color: #F87171; font-size: 9pt;")
            self.info_lbl.setText(job.error or f"Job {job.stage.lower()}.")

    def _toggle_play(self):
        if not self._media_player:
            return
        if self._media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._media_player.pause()
        else:
            self._media_player.play()

    def _open_file(self):
        if self._media_path and os.path.exists(self._media_path):
            os.startfile(self._media_path)

    def _open_folder(self):
        if self._media_path and os.path.exists(self._media_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._media_path)])
