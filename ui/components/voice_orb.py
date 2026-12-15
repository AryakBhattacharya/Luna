from __future__ import annotations

import math
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtOpenGLWidgets import QOpenGLWidget

from audio.audio_telemetry import AudioAnalyzer, AudioTelemetryFrame
from ui.components.theme_tokens import get_active_theme_tokens


class OrbState:
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    REFLECTING = "REFLECTING"
    ERROR = "ERROR"

    ALL = (
        IDLE,
        LISTENING,
        TRANSCRIBING,
        THINKING,
        SPEAKING,
        INTERRUPTED,
        REFLECTING,
        ERROR,
    )


class VoiceOrbWidget(QOpenGLWidget):
    """
    Modular, hardware-accelerated Luna Voice Orb renderer.
    Designed behind a clean state + AudioAnalyzer interface so it can be
    swapped (e.g. for Live2D) without modifying STT, TTS, or ConversationManager.
    """

    def __init__(self, audio_analyzer: Optional[AudioAnalyzer] = None, parent=None):
        super().__init__(parent)
        self.audio_analyzer = audio_analyzer
        self._state = OrbState.IDLE
        self._phase = 0.0
        self._breath = 0.0
        self._rms = 0.0
        self._low = 0.0
        self._mid = 0.0
        self._high = 0.0
        self._interrupt_flash = 0.0
        self._active = False

        self.setMinimumSize(220, 220)

        self._timer = QTimer(self)
        self._timer.setInterval(25)  # ~40 FPS smooth animation
        self._timer.timeout.connect(self._tick)

    def set_audio_analyzer(self, analyzer: Optional[AudioAnalyzer]) -> None:
        self.audio_analyzer = analyzer

    def set_state(self, state: str) -> None:
        norm = (state or OrbState.IDLE).upper()
        if norm not in OrbState.ALL:
            norm = OrbState.IDLE
        if norm == OrbState.INTERRUPTED:
            self._interrupt_flash = 1.0
        self._state = norm
        self.update()

    def get_state(self) -> str:
        return self._state

    def set_active(self, active: bool) -> None:
        """Pause rendering timer when Voice Stage is hidden to save CPU/GPU."""
        self._active = bool(active)
        if self._active:
            if not self._timer.isActive():
                self._timer.start()
        else:
            if self._timer.isActive():
                self._timer.stop()

    def set_audio_frame(self, frame: AudioTelemetryFrame) -> None:
        self._rms = max(0.0, min(1.0, float(frame.rms)))
        self._low = max(0.0, min(1.0, float(frame.low)))
        self._mid = max(0.0, min(1.0, float(frame.mid)))
        self._high = max(0.0, min(1.0, float(frame.high)))

    def _tick(self) -> None:
        if self.audio_analyzer is not None:
            if self._state in (OrbState.LISTENING, OrbState.SPEAKING):
                frame = self.audio_analyzer.snapshot()
                self.audio_analyzer.decay(0.90)
            else:
                frame = self.audio_analyzer.decay(0.80)
            self.set_audio_frame(frame)

        speed_map = {
            OrbState.IDLE: 0.022,
            OrbState.LISTENING: 0.045 + self._rms * 0.05,
            OrbState.TRANSCRIBING: 0.065,
            OrbState.THINKING: 0.055,
            OrbState.SPEAKING: 0.055 + self._rms * 0.08,
            OrbState.INTERRUPTED: 0.09,
            OrbState.REFLECTING: 0.018,
            OrbState.ERROR: 0.02,
        }
        self._phase += speed_map.get(self._state, 0.025)
        self._breath += 0.035
        if self._interrupt_flash > 0.0:
            self._interrupt_flash = max(0.0, self._interrupt_flash - 0.06)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_orb(painter, self.width(), self.height())
        painter.end()

    def _draw_orb(self, p: QPainter, w: int, h: int) -> None:
        tokens = get_active_theme_tokens()
        cx = w * 0.5
        cy = h * 0.5
        base_r = min(w, h) * 0.30

        # Subtle floating Y offset in IDLE / REFLECTING
        float_y = math.sin(self._breath * 0.8) * (4.0 if self._state in (OrbState.IDLE, OrbState.REFLECTING) else 1.5)
        cy += float_y

        # State-derived color accent
        primary = QColor(tokens.primary)
        accent = QColor(tokens.accent)
        glow = QColor(tokens.glow)
        if self._state == OrbState.ERROR:
            primary = QColor(tokens.error)
            accent = tokens.error.lighter(115)
            glow = tokens.error.lighter(130)
        elif self._state == OrbState.INTERRUPTED or self._interrupt_flash > 0.1:
            primary = QColor(tokens.warn)
            accent = tokens.warn.lighter(120)
            glow = tokens.warn.lighter(135)
        elif self._state == OrbState.SPEAKING:
            accent = tokens.glow

        # Audio-driven radius breathing
        breath_amp = 0.028 * math.sin(self._breath)
        audio_scale = 1.0 + breath_amp
        if self._state == OrbState.LISTENING:
            audio_scale += self._rms * 0.12
        elif self._state == OrbState.SPEAKING:
            audio_scale += self._rms * 0.16 + self._low * 0.05
        elif self._state == OrbState.INTERRUPTED:
            audio_scale -= self._interrupt_flash * 0.08

        r = max(24.0, base_r * audio_scale)

        # 1. Outer Ambient Halo
        halo_r = r * (1.72 + self._rms * 0.35)
        halo_grad = QRadialGradient(cx, cy, halo_r)
        c_halo = QColor(glow)
        c_halo.setAlpha(int(48 + self._rms * 65))
        c_halo_mid = QColor(primary)
        c_halo_mid.setAlpha(int(20 + self._rms * 25))
        c_clear = QColor(primary)
        c_clear.setAlpha(0)
        halo_grad.setColorAt(0.0, c_halo)
        halo_grad.setColorAt(0.52, c_halo_mid)
        halo_grad.setColorAt(1.0, c_clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo_grad))
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        # 2. Organic Deformed Liquid-Glass Outer Shell
        shell_path = self._build_organic_contour(cx, cy, r)
        p.save()
        p.setClipPath(shell_path)

        # Base translucent sphere gradient
        sphere_grad = QRadialGradient(cx - r * 0.25, cy - r * 0.28, r * 1.35)
        c_core = QColor(accent)
        c_core.setAlpha(170)
        c_mid = QColor(primary)
        c_mid.setAlpha(205)
        c_edge = QColor(tokens.surface2)
        c_edge.setAlpha(235)
        sphere_grad.setColorAt(0.0, c_core)
        sphere_grad.setColorAt(0.55, c_mid)
        sphere_grad.setColorAt(1.0, c_edge)
        p.fillPath(shell_path, QBrush(sphere_grad))

        # 3. Fluid Internal Energy Ribbons (Conical + Wave layers)
        con_grad = QConicalGradient(cx, cy, (self._phase * 42.0) % 360.0)
        c1 = QColor(glow)
        c1.setAlpha(120 if self._state != OrbState.REFLECTING else 70)
        c2 = QColor(tokens.surface1)
        c2.setAlpha(40)
        c3 = QColor(primary)
        c3.setAlpha(140)
        con_grad.setColorAt(0.0, c1)
        con_grad.setColorAt(0.35, c2)
        con_grad.setColorAt(0.7, c3)
        con_grad.setColorAt(1.0, c1)
        p.fillPath(shell_path, QBrush(con_grad))

        # Internal audio-reactive fluid waves
        self._draw_internal_waves(p, cx, cy, r, glow, accent)

        # 4. Top-Left Liquid-Glass Specular Highlight
        spec_rect = QRectF(cx - r * 0.62, cy - r * 0.68, r * 0.92, r * 0.56)
        spec_grad = QRadialGradient(spec_rect.center(), r * 0.55)
        c_spec = QColor(255, 255, 255, 115)
        c_spec_end = QColor(255, 255, 255, 0)
        spec_grad.setColorAt(0.0, c_spec)
        spec_grad.setColorAt(1.0, c_spec_end)
        p.setBrush(QBrush(spec_grad))
        p.drawEllipse(spec_rect)

        p.restore()

        # 5. Crisp Fresnel Rim Lighting
        rim_color = QColor(glow)
        rim_color.setAlpha(int(140 + self._high * 90))
        p.setPen(QPen(rim_color, 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shell_path)

        # 6. Subtle orbital focus arc in THINKING / TRANSCRIBING
        if self._state in (OrbState.THINKING, OrbState.TRANSCRIBING, OrbState.REFLECTING):
            arc_r = r * 1.16
            arc_rect = QRectF(cx - arc_r, cy - arc_r, arc_r * 2, arc_r * 2)
            arc_color = QColor(accent)
            arc_color.setAlpha(150 if self._state != OrbState.REFLECTING else 85)
            p.setPen(QPen(arc_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            start_deg = int((self._phase * 90.0) % 360) * 16
            span_deg = (110 if self._state == OrbState.TRANSCRIBING else 75) * 16
            p.drawArc(arc_rect, start_deg, span_deg)

    def _build_organic_contour(self, cx: float, cy: float, r: float) -> QPainterPath:
        pts = []
        steps = 64
        deform = 0.014
        if self._state == OrbState.LISTENING:
            deform = 0.02 + self._rms * 0.08 + self._mid * 0.04
        elif self._state == OrbState.SPEAKING:
            deform = 0.025 + self._rms * 0.11 + self._low * 0.05
        elif self._state in (OrbState.THINKING, OrbState.TRANSCRIBING):
            deform = 0.024

        for i in range(steps):
            theta = (i / float(steps)) * math.tau
            wave = (
                math.sin(theta * 3.0 + self._phase * 1.7) * 0.55
                + math.cos(theta * 5.0 - self._phase * 1.2) * 0.30
                + math.sin(theta * 7.0 + self._phase * 2.4) * (0.15 + self._high * 0.35)
            )
            ri = r * (1.0 + deform * wave)
            pts.append(QPointF(cx + math.cos(theta) * ri, cy + math.sin(theta) * ri))

        path = QPainterPath()
        path.moveTo(pts[0])
        for i in range(steps):
            p1 = pts[i]
            p2 = pts[(i + 1) % steps]
            mid = QPointF((p1.x() + p2.x()) * 0.5, (p1.y() + p2.y()) * 0.5)
            path.quadTo(p1, mid)
        path.closeSubpath()
        return path

    def _draw_internal_waves(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        r: float,
        glow: QColor,
        accent: QColor,
    ) -> None:
        amp_base = r * (0.08 + self._rms * 0.22 + self._mid * 0.08)
        for layer_idx, (freq, speed, alpha, col) in enumerate((
            (2.2, 1.3, 95, glow),
            (3.4, -1.7, 70, accent),
        )):
            wave_path = QPainterPath()
            y_off = cy + (layer_idx - 0.5) * r * 0.16
            x_start = cx - r * 1.1
            x_end = cx + r * 1.1
            n_pts = 36
            for i in range(n_pts + 1):
                t = i / float(n_pts)
                x = x_start + (x_end - x_start) * t
                env = math.sin(t * math.pi)
                y = y_off + math.sin(t * freq * math.pi + self._phase * speed) * amp_base * env
                if i == 0:
                    wave_path.moveTo(x, y)
                else:
                    wave_path.lineTo(x, y)
            wave_path.lineTo(x_end, cy + r * 1.2)
            wave_path.lineTo(x_start, cy + r * 1.2)
            wave_path.closeSubpath()
            c_fill = QColor(col)
            c_fill.setAlpha(alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(c_fill))
            p.drawPath(wave_path)
