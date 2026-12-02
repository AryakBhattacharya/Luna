import math
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter
from PyQt6.QtWidgets import QWidget, QFrame, QHBoxLayout, QLabel


class WaveformWidget(QWidget):
    """
    Animated 5-bar waveform indicator for the FloatingPill.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 22)
        self._phase = 0.0
        self._color = QColor("#3B82F6")
        self._active = True

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(45)

    def set_style(self, color: str, active: bool = True):
        self._color = QColor(color)
        self._active = active
        if active and not self._timer.isActive():
            self._timer.start(45)
        elif not active and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self):
        self._phase += 0.35
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(self._color)
        painter.setPen(Qt.PenStyle.NoPen)

        bar_count = 5
        bar_width = 3
        gap = 3
        total_w = bar_count * bar_width + (bar_count - 1) * gap
        start_x = (self.width() - total_w) // 2
        center_y = self.height() / 2.0

        for i in range(bar_count):
            if self._active:
                amp = 0.35 + 0.65 * abs(math.sin(self._phase + i * 0.75))
            else:
                amp = 0.25
            h = max(4.0, amp * (self.height() - 4))
            x = start_x + i * (bar_width + gap)
            y = center_y - h / 2.0
            painter.drawRoundedRect(int(x), int(y), bar_width, int(h), 1.5, 1.5)


class FloatingPill(QWidget):
    """
    Android/Gemini-style floating pill shown at the bottom-center of the screen
    whenever Luna is awake in voice conversation mode (even if MainWindow is in tray).
    """

    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedHeight(50)
        self.setMinimumWidth(240)
        self.setMaximumWidth(440)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.frame = QFrame(self)
        self.frame.setObjectName("pillFrame")
        self.frame.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.frame.setStyleSheet(
            """
            QFrame#pillFrame {
                background-color: rgba(17, 24, 39, 240);
                border: 1.5px solid #3B82F6;
                border-radius: 23px;
            }
            """
        )

        layout = QHBoxLayout(self.frame)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(10)

        self.waveform = WaveformWidget(self.frame)
        layout.addWidget(self.waveform)

        self.label = QLabel("Luna • Listening...")
        self.label.setStyleSheet(
            "color: #F9FAFB; font-size: 10pt; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self.label)

        outer.addWidget(self.frame)

    def set_state(self, text: str, color: str = "#3B82F6"):
        self.label.setText(f"Luna • {text}")
        self.waveform.set_style(color, active=True)
        self.adjustSize()
        self.reposition()

    def reposition(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + geo.height() - self.height() - 32
        self.move(x, y)

    def show_pill(self, text: str = "Listening...", color: str = "#3B82F6"):
        self.set_state(text, color)
        self.show()
        self.raise_()

    def hideEvent(self, event):
        self.waveform.set_style("#3B82F6", active=False)
        super().hideEvent(event)

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)
