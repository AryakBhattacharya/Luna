import math
from PyQt6.QtCore import Qt, QRectF, QPointF
from PyQt6.QtGui import (
    QPainter, QColor, QLinearGradient, QRadialGradient,
    QPen, QPainterPath, QPixmap, QIcon
)
from PyQt6.QtWidgets import QWidget


def paint_luna_logo(painter: QPainter, rect: QRectF, glow: bool = True):
    """Draw the canonical Luna crescent-and-orbit mark inside `rect`."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    size = min(rect.width(), rect.height())
    cx = rect.center().x()
    cy = rect.center().y()
    scale = size / 128.0

    painter.translate(cx - 64.0 * scale, cy - 64.0 * scale)
    painter.scale(scale, scale)

    if glow:
        rad = QRadialGradient(64, 64, 58)
        rad.setColorAt(0.0, QColor(216, 180, 254, 95))
        rad.setColorAt(0.55, QColor(167, 139, 250, 32))
        rad.setColorAt(1.0, QColor(8, 10, 18, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rad)
        painter.drawEllipse(QRectF(6, 6, 116, 116))

    # Orbital ring (tilted -22 deg)
    painter.save()
    painter.translate(64, 66)
    painter.rotate(-22)
    orbit_grad = QLinearGradient(-50, -18, 50, 18)
    orbit_grad.setColorAt(0.0, QColor(216, 180, 254, 225))
    orbit_grad.setColorAt(0.5, QColor(167, 139, 250, 110))
    orbit_grad.setColorAt(1.0, QColor(196, 181, 253, 225))
    pen = QPen(orbit_grad, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(-50, -18, 100, 36))
    painter.restore()

    # Crescent moon
    outer = QPainterPath()
    outer.addEllipse(QPointF(64, 64), 34, 34)
    inner = QPainterPath()
    inner.addEllipse(QPointF(77, 56), 27, 27)
    crescent = outer.subtracted(inner)

    c_grad = QLinearGradient(28, 24, 92, 98)
    c_grad.setColorAt(0.0, QColor("#F4F3FA"))
    c_grad.setColorAt(0.5, QColor("#C4B5FD"))
    c_grad.setColorAt(1.0, QColor("#A78BFA"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(c_grad)
    painter.drawPath(crescent)

    # 4-point orbital star sparkle
    star = QPainterPath()
    sx, sy, r_outer, r_inner = 88.0, 46.0, 9.0, 2.4
    star.moveTo(sx, sy - r_outer)
    star.lineTo(sx + r_inner, sy - r_inner)
    star.lineTo(sx + r_outer, sy)
    star.lineTo(sx + r_inner, sy + r_inner)
    star.lineTo(sx, sy + r_outer)
    star.lineTo(sx - r_inner, sy + r_inner)
    star.lineTo(sx - r_outer, sy)
    star.lineTo(sx - r_inner, sy - r_inner)
    star.closeSubpath()
    painter.setBrush(QColor("#F4F3FA"))
    painter.drawPath(star)

    # Small orbital node dot
    painter.setBrush(QColor("#D8B4FE"))
    painter.drawEllipse(QPointF(24, 82), 3.0, 3.0)

    painter.restore()


def create_luna_icon(size: int = 64) -> QIcon:
    """Create a QIcon of the canonical Luna logo for window/tray icons."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    paint_luna_logo(painter, QRectF(0, 0, size, size), glow=True)
    painter.end()
    return QIcon(pm)


class LunaLogoWidget(QWidget):
    """Scalable widget rendering the canonical Luna crescent-and-orbit logo."""

    def __init__(self, size: int = 44, glow: bool = True, parent=None):
        super().__init__(parent)
        self._glow = glow
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_luna_logo(painter, QRectF(self.rect()), glow=self._glow)
        painter.end()
