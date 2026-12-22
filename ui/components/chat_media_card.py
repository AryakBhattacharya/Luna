import math
import os
import subprocess
from PyQt6.QtCore import QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from ui.components.video_surface import SafeVideoWidget
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from services.media_job_store import ACTIVE_JOB_STATES, MediaJob


_STAGE_LABELS = {
    "QUEUED": "Preparing image...",
    "GENERATING_REFERENCE_IMAGES": "Generating image...",
    "RENDERING": "Refining details...",
    "VALIDATING_FIDELITY": "Refining facial and textile realism...",
}


def _round_pixmap(pix: QPixmap, radius: int = 16) -> QPixmap:
    if pix.isNull():
        return pix
    out = QPixmap(pix.size())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pix.width(), pix.height()), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pix)
    p.end()
    return out


class _ShimmerDotCanvas(QWidget):
    """Gemini-style shimmering halftone dot-matrix loading canvas."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._phase = 0.0
        self._progress_pct = 0
        self.setFixedSize(360, 340)
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)

    def set_progress(self, pct: int) -> None:
        val = max(0, min(100, int(pct)))
        if val != self._progress_pct:
            self._progress_pct = val
            self.update()

    def set_animating(self, active: bool) -> None:
        if active:
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.08) % (math.tau * 4.0)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), 18, 18)
        p.setClipPath(clip)
        p.fillRect(0, 0, w, h, QColor("#11131A"))

        spacing = 8
        cx = w * (0.35 + 0.25 * math.sin(self._phase * 0.45))
        cy = h * (0.35 + 0.25 * math.cos(self._phase * 0.35))
        max_dist = math.hypot(w, h) * 0.55

        p.setPen(Qt.PenStyle.NoPen)
        for y in range(6, h - 4, spacing):
            dy = y - cy
            # Soft edge vignette
            vy = 1.0 - max(0.0, (abs(y - h * 0.5) / (h * 0.52)) ** 2.2)
            if vy <= 0.05:
                continue
            for x in range(6, w - 4, spacing):
                vx = 1.0 - max(0.0, (abs(x - w * 0.5) / (w * 0.52)) ** 2.2)
                if vx <= 0.05:
                    continue
                dx = x - cx
                dist = math.hypot(dx, dy)
                wave = 0.5 + 0.5 * math.sin(dist * 0.045 - self._phase * 2.2)
                glow = max(0.0, 1.0 - dist / max_dist)
                intensity = min(1.0, (0.20 + 0.80 * wave * (0.35 + 0.65 * glow)) * vx * vy)

                # Iridescent shimmer across violet, cyan, and warm rose/gold
                hue_shift = (dx * 0.012 + dy * 0.010 - self._phase * 0.7)
                r = int(42 + intensity * (155 + 55 * math.sin(hue_shift)))
                g = int(44 + intensity * (135 + 55 * math.sin(hue_shift + 2.1)))
                b = int(58 + intensity * (175 + 45 * math.sin(hue_shift + 4.2)))
                a = int(35 + 205 * intensity)

                radius = 1.35 + 1.15 * intensity
                p.setBrush(QColor(max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), max(0, min(255, a))))
                p.drawEllipse(QRectF(x - radius, y - radius, radius * 2.0, radius * 2.0))

        # Subtle progress percentage pill in bottom-right corner
        if self._progress_pct > 0:
            pill_w, pill_h = 54, 24
            pill_rect = QRectF(w - pill_w - 12, h - pill_h - 12, pill_w, pill_h)
            p.setPen(QColor(255, 255, 255, 36))
            p.setBrush(QColor(15, 17, 28, 195))
            p.drawRoundedRect(pill_rect, 12, 12)
            p.setPen(QColor("#E6E3F8"))
            font = p.font()
            font.setPointSize(9)
            font.setWeight(font.Weight.DemiBold)
            p.setFont(font)
            p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, f"{self._progress_pct}%")


class _ImageLightboxDialog(QDialog):
    """Gemini-style in-app lightbox viewer for generated images."""

    edit_clicked = pyqtSignal()
    regenerate_clicked = pyqtSignal()

    def __init__(self, image_path: str, parent=None):
        super().__init__(parent)
        self._image_path = image_path
        self._orig_pix = QPixmap(image_path)

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        host = parent.window() if parent is not None else None
        if host is not None and host.isVisible():
            self.setGeometry(host.geometry())
        else:
            screen = QApplication.primaryScreen()
            if screen is not None:
                self.setGeometry(screen.availableGeometry())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        backdrop = QFrame()
        backdrop.setStyleSheet("background-color: rgba(10, 11, 18, 238);")
        root.addWidget(backdrop)

        lay = QVBoxLayout(backdrop)
        lay.setContentsMargins(24, 18, 24, 24)
        lay.setSpacing(14)

        # Top toolbar
        top = QHBoxLayout()
        top.setSpacing(8)

        btn_qss = (
            "QPushButton { background-color: rgba(25, 27, 42, 220); color: #F4F3FA; "
            "border: 1px solid rgba(255, 255, 255, 42); border-radius: 16px; "
            "padding: 6px 14px; font-size: 9pt; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(48, 42, 82, 240); border-color: #A78BFA; }"
        )

        close_btn = QPushButton("✕  Close")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(btn_qss)
        close_btn.clicked.connect(self.accept)
        top.addWidget(close_btn)

        name_lbl = QLabel(os.path.basename(image_path))
        name_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent; padding-left: 8px;")
        top.addWidget(name_lbl, 1)

        edit_btn = QPushButton("Edit")
        edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        edit_btn.setStyleSheet(btn_qss)
        edit_btn.clicked.connect(self._on_edit)
        top.addWidget(edit_btn)

        copy_btn = QPushButton("Copy")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.setStyleSheet(btn_qss)
        copy_btn.clicked.connect(self._on_copy)
        top.addWidget(copy_btn)

        folder_btn = QPushButton("Show in Folder")
        folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        folder_btn.setStyleSheet(btn_qss)
        folder_btn.clicked.connect(self._on_folder)
        top.addWidget(folder_btn)

        regen_btn = QPushButton("Regenerate")
        regen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        regen_btn.setStyleSheet(btn_qss)
        regen_btn.clicked.connect(self._on_regen)
        top.addWidget(regen_btn)

        lay.addLayout(top)

        self._img_lbl = QLabel()
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self._img_lbl, 1)

        self._refresh_pixmap()

    def _refresh_pixmap(self) -> None:
        if self._orig_pix.isNull():
            return
        max_w = max(320, self.width() - 80)
        max_h = max(240, self.height() - 110)
        scaled = self._orig_pix.scaled(
            max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self._img_lbl.setPixmap(_round_pixmap(scaled, radius=14))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_pixmap()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            # Close when clicking backdrop outside the image pixmap
            pix = self._img_lbl.pixmap()
            if pix is not None and not pix.isNull():
                lbl_pos = self._img_lbl.mapFrom(self, event.pos())
                pw, ph = pix.width(), pix.height()
                ox = (self._img_lbl.width() - pw) // 2
                oy = (self._img_lbl.height() - ph) // 2
                if not QRectF(ox, oy, pw, ph).contains(lbl_pos.x(), lbl_pos.y()):
                    self.accept()
                    return
        super().mousePressEvent(event)

    def _on_edit(self) -> None:
        self.accept()
        self.edit_clicked.emit()

    def _on_regen(self) -> None:
        self.accept()
        self.regenerate_clicked.emit()

    def _on_copy(self) -> None:
        if not self._orig_pix.isNull():
            QApplication.clipboard().setPixmap(self._orig_pix)

    def _on_folder(self) -> None:
        if self._image_path and os.path.exists(self._image_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._image_path)])


class ChatMediaCard(QWidget):
    """Inline background-generation card & finished media preview inside Luna Chat."""

    cancel_requested = pyqtSignal(str)
    retry_requested = pyqtSignal(str)
    regenerate_requested = pyqtSignal(str)
    edit_requested = pyqtSignal(str, str)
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

        # Header row (hidden for clean completed image display)
        self.hdr_widget = QWidget()
        hdr = QHBoxLayout(self.hdr_widget)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        self.title_lbl = QLabel(job.title or "Media Generation")
        self.title_lbl.setStyleSheet("font-weight: 700; color: #F4F3FA; background: transparent;")
        self.title_lbl.setWordWrap(True)
        hdr.addWidget(self.title_lbl, 1)

        self.stage_badge = QLabel(job.stage)
        self.stage_badge.setObjectName("platformBadge")
        hdr.addWidget(self.stage_badge)
        layout.addWidget(self.hdr_widget)

        self.shimmer_status_lbl = QLabel("✦  Generating image...")
        self.shimmer_status_lbl.setStyleSheet("color: #D8D4F2; font-size: 9.5pt; font-weight: 500; background: transparent;")
        self.shimmer_status_lbl.setVisible(False)
        layout.addWidget(self.shimmer_status_lbl)

        self.shimmer_canvas = _ShimmerDotCanvas()
        self.shimmer_canvas.setVisible(False)
        layout.addWidget(self.shimmer_canvas, 0, Qt.AlignmentFlag.AlignLeft)

        self.info_lbl = QLabel("")
        self.info_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
        self.info_lbl.setWordWrap(True)
        layout.addWidget(self.info_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)

        # Media Preview area with top-right overlay controls (Edit & •••)
        self.image_container = QWidget()
        self.image_container.setVisible(False)
        img_grid = QGridLayout(self.image_container)
        img_grid.setContentsMargins(0, 0, 0, 0)

        self.image_preview = QLabel()
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.image_preview.setToolTip("Click to open image")
        self.image_preview.mousePressEvent = self._on_image_clicked
        self.image_preview.setStyleSheet("background: transparent; border-radius: 16px;")
        img_grid.addWidget(self.image_preview, 0, 0)

        self.overlay_bar = QWidget(self.image_container)
        ov_l = QHBoxLayout(self.overlay_bar)
        ov_l.setContentsMargins(10, 10, 10, 10)
        ov_l.setSpacing(6)

        pill_qss = (
            "QPushButton { background-color: rgba(15, 17, 28, 200); color: #F4F3FA; "
            "border: 1px solid rgba(255, 255, 255, 48); border-radius: 14px; "
            "padding: 4px 12px; font-size: 8.5pt; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(37, 32, 64, 230); border-color: #A78BFA; }"
        )
        self.edit_btn = QPushButton("Edit")
        self.edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_btn.setStyleSheet(pill_qss)
        self.edit_btn.clicked.connect(lambda: self.edit_requested.emit(self.job.job_id, self._media_path))
        ov_l.addWidget(self.edit_btn)

        self.more_btn = QPushButton("•••")
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setStyleSheet(pill_qss)
        self.more_btn.clicked.connect(self._show_more_menu)
        ov_l.addWidget(self.more_btn)

        img_grid.addWidget(self.overlay_bar, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.image_container, 0, Qt.AlignmentFlag.AlignLeft)

        self.video_widget = SafeVideoWidget()
        self.video_widget.setMinimumHeight(220)
        self.video_widget.setVisible(False)
        self.video_widget.setStyleSheet("background-color: #0D101B; border-radius: 8px;")
        layout.addWidget(self.video_widget)

        # Action buttons
        self.btn_widget = QWidget()
        btn_row = QHBoxLayout(self.btn_widget)
        btn_row.setContentsMargins(0, 0, 0, 0)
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
        layout.addWidget(self.btn_widget)

        outer.addWidget(self.card)
        outer.addStretch()
        self.update_job(job)

    def update_job(self, job: MediaJob):
        self.job = job
        self.stage_badge.setText(job.stage)
        self.progress_bar.setValue(max(0, min(100, job.progress_pct)))
        self.view_proj_btn.setVisible(bool(job.project_id))

        is_active = job.stage in ACTIVE_JOB_STATES
        is_image_job = job.job_type in ("image_gen", "image_edit")
        self.cancel_btn.setVisible(is_active)
        self.retry_btn.setVisible(job.stage in ("FAILED", "CANCELLED"))
        self.regen_btn.setVisible(job.stage == "COMPLETED" and not is_image_job)

        if is_active:
            if is_image_job:
                self.hdr_widget.setVisible(False)
                self.info_lbl.setVisible(False)
                self.progress_bar.setVisible(False)
                pct = max(0, min(100, int(job.progress_pct or 0)))
                stage_txt = _STAGE_LABELS.get(job.stage, "Generating image...")
                self.shimmer_status_lbl.setText(f"✦  {stage_txt} ({pct}%)" if pct > 0 else f"✦  {stage_txt}")
                self.shimmer_status_lbl.setVisible(True)
                self.shimmer_canvas.set_progress(pct)
                self.shimmer_canvas.setVisible(True)
                self.shimmer_canvas.set_animating(True)
                self.card.setStyleSheet("QFrame#downloadCard { background: transparent; border: none; }")
            else:
                self.hdr_widget.setVisible(True)
                self.shimmer_status_lbl.setVisible(False)
                self.shimmer_canvas.setVisible(False)
                self.shimmer_canvas.set_animating(False)
                scenes_txt = f" ({job.completed_scenes}/{job.total_scenes} scenes)" if job.total_scenes > 0 else ""
                self.info_lbl.setVisible(True)
                self.info_lbl.setText(f"Running in background: {job.stage}{scenes_txt} · {job.progress_pct}%")
                self.progress_bar.setVisible(True)
            self.btn_widget.setVisible(True)
        elif job.stage == "COMPLETED":
            self.shimmer_status_lbl.setVisible(False)
            self.shimmer_canvas.setVisible(False)
            self.shimmer_canvas.set_animating(False)
            self.progress_bar.setVisible(False)

            out = job.output_files[0] if job.output_files else ""
            self._media_path = out
            self.open_btn.setVisible(bool(out and os.path.exists(out)))
            self.folder_btn.setVisible(bool(out and os.path.exists(out)))

            if out and os.path.exists(out) and out.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                pix = QPixmap(out).scaled(
                    460, 460, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                self.image_preview.setPixmap(_round_pixmap(pix, radius=16))
                self.image_container.setVisible(True)
                self.video_widget.setVisible(False)
                self.play_btn.setVisible(False)
                self.hdr_widget.setVisible(False)
                self.info_lbl.setVisible(False)
                self.btn_widget.setVisible(False)
                self.card.setStyleSheet("QFrame#downloadCard { background: transparent; border: none; }")
            else:
                self.hdr_widget.setVisible(True)
                self.image_container.setVisible(False)
                self.video_widget.setVisible(True)
                self.play_btn.setVisible(True)
                self.info_lbl.setVisible(True)
                self.btn_widget.setVisible(True)
                self.card.setStyleSheet("")
                if out and os.path.exists(out):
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
            self.hdr_widget.setVisible(True)
            self.shimmer_status_lbl.setVisible(False)
            self.shimmer_canvas.setVisible(False)
            self.shimmer_canvas.set_animating(False)
            self.progress_bar.setVisible(False)
            self.info_lbl.setVisible(True)
            self.info_lbl.setStyleSheet("color: #F87171; font-size: 9pt; background: transparent;")
            self.info_lbl.setText(job.error or f"Job {job.stage.lower()}.")
            self.btn_widget.setVisible(True)
            self.card.setStyleSheet("")

    def _show_more_menu(self):
        menu = QMenu(self)
        act_open = menu.addAction("Open Image")
        act_copy = menu.addAction("Copy Image")
        act_folder = menu.addAction("Show in Folder")
        menu.addSeparator()
        act_regen = menu.addAction("Regenerate")
        chosen = menu.exec(self.more_btn.mapToGlobal(self.more_btn.rect().bottomRight()))
        if chosen == act_open:
            self._open_file()
        elif chosen == act_copy:
            self._copy_image()
        elif chosen == act_folder:
            self._open_folder()
        elif chosen == act_regen:
            self.regenerate_requested.emit(self.job.job_id)

    def _copy_image(self):
        if self._media_path and os.path.exists(self._media_path):
            pix = QPixmap(self._media_path)
            if not pix.isNull():
                QApplication.clipboard().setPixmap(pix)

    def _toggle_play(self):
        if not self._media_player:
            return
        if self._media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._media_player.pause()
        else:
            self._media_player.play()

    def _on_image_clicked(self, event):
        if event is not None and hasattr(event, "button") and event.button() != Qt.MouseButton.LeftButton:
            return
        self._open_file()

    def _open_file(self):
        if self._media_path and os.path.exists(self._media_path):
            if self._media_path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                dlg = _ImageLightboxDialog(self._media_path, parent=self)
                dlg.edit_clicked.connect(lambda: self.edit_requested.emit(self.job.job_id, self._media_path))
                dlg.regenerate_clicked.connect(lambda: self.regenerate_requested.emit(self.job.job_id))
                dlg.exec()
            else:
                os.startfile(self._media_path)

    def _open_folder(self):
        if self._media_path and os.path.exists(self._media_path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self._media_path)])
