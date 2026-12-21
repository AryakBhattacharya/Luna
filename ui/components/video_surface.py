"""Raster-safe video preview widget using QVideoSink -> QLabel (avoids Windows QVideoWidget native HWND resize glitches)."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtMultimedia import QVideoSink
from PyQt6.QtWidgets import QLabel, QSizePolicy


class SafeVideoWidget(QLabel):
    """Displays QMediaPlayer frames via QVideoSink without creating a native D3D11 child HWND."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._last_pixmap: QPixmap | None = None
        self.video_sink = QVideoSink(self)
        self.video_sink.videoFrameChanged.connect(self._on_frame)

    def attach_player(self, player) -> None:
        player.setVideoOutput(self.video_sink)

    def _on_frame(self, frame) -> None:
        if not frame.isValid():
            return
        img = frame.toImage()
        if img.isNull():
            return
        self._last_pixmap = QPixmap.fromImage(img)
        self._render_scaled()

    def _render_scaled(self) -> None:
        if self._last_pixmap is None or self._last_pixmap.isNull():
            return
        sz = self.size()
        if sz.width() <= 1 or sz.height() <= 1:
            return
        self.setPixmap(
            self._last_pixmap.scaled(
                sz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._render_scaled()
