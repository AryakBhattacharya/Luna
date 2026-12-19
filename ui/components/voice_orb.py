from __future__ import annotations

import math
from typing import Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPen,
    QRadialGradient,
    QSurfaceFormat,
)
from PyQt6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVersionFunctionsFactory,
    QOpenGLVersionProfile,
    QOpenGLVertexArrayObject,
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


_VERT_SHADER = """
attribute vec2 aPos;
varying vec2 vUv;
void main() {
    vUv = aPos * 0.5 + 0.5;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

_FRAG_SHADER = """
#ifdef GL_ES
precision highp float;
#endif

varying vec2 vUv;

uniform vec2 u_res;
uniform float u_time;
uniform int u_state;      // 0:IDLE, 1:LISTEN, 2:TRANSCRIBE, 3:THINK, 4:SPEAK, 5:INTERRUPT, 6:REFLECT, 7:ERROR
uniform float u_rms;
uniform float u_low;
uniform float u_mid;
uniform float u_high;
uniform vec3 u_bg;
uniform vec3 u_primary;
uniform vec3 u_accent;
uniform vec3 u_glow;
uniform vec3 u_warn;
uniform vec3 u_error;

mat2 rot2(float a) {
    float c = cos(a), s = sin(a);
    return mat2(c, -s, s, c);
}

// Smooth minimum for liquid-glass blending
float smin(float a, float b, float k) {
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}

// 3D Torus-knot / twisted glass ribbon SDF for Idle/Listening
float sdTorusKnot(vec3 p, float t, float rms) {
    p.xz *= rot2(t * 0.35);
    p.xy *= rot2(t * 0.22);
    float r1 = 0.52 + rms * 0.08;
    float r2 = 0.21 + rms * 0.05;
    float a = atan(p.z, p.x);
    vec2 cp = vec2(length(p.xz) - r1, p.y);
    float twist = a * 2.5 + t * 0.6;
    cp *= rot2(twist);
    float d1 = length(cp - vec2(r2, 0.0)) - (0.14 + 0.03 * sin(a * 3.0 + t));
    float d2 = length(cp + vec2(r2, 0.0)) - (0.12 + 0.03 * cos(a * 2.0 - t));
    cp *= rot2(1.047);
    float d3 = length(cp - vec2(r2 * 0.85, 0.0)) - 0.11;
    return smin(smin(d1, d2, 0.14), d3, 0.14);
}

// Organic liquid-glass sphere SDF for Speaking / Thinking / Reflecting
float sdLiquidSphere(vec3 p, float t, float rms, float low, float mid, float high, int st) {
    float baseR = 0.74 + rms * 0.12 + low * 0.05;
    if (st == 5) baseR -= 0.06; // interrupted contraction
    float d = length(p) - baseR;
    float amp = (st == 4) ? (0.045 + rms * 0.085 + mid * 0.04) :
                (st == 1) ? (0.025 + rms * 0.06) :
                (st == 3) ? 0.015 : 0.008;
    float disp = sin(p.x * 4.2 + t * 2.1) * cos(p.y * 3.8 - t * 1.6) * sin(p.z * 4.5 + t * 1.3);
    disp += 0.4 * sin(p.y * 7.5 + t * 3.0) * (0.2 + high);
    return d + disp * amp;
}

float mapScene(vec3 p) {
    if (u_state == 0 || u_state == 1) {
        return sdTorusKnot(p, u_time, u_rms);
    }
    return sdLiquidSphere(p, u_time, u_rms, u_low, u_mid, u_high, u_state);
}

vec3 calcNormal(vec3 p) {
    vec2 e = vec2(0.0025, 0.0);
    return normalize(vec3(
        mapScene(p + e.xyy) - mapScene(p - e.xyy),
        mapScene(p + e.yxy) - mapScene(p - e.yxy),
        mapScene(p + e.yyx) - mapScene(p - e.yyx)
    ));
}

void main() {
    vec2 uv = (gl_FragCoord.xy - 0.5 * u_res) / min(u_res.x, u_res.y);
    uv *= 2.25;

    vec3 col = u_bg;
    vec3 tintPrimary = u_primary;
    vec3 tintAccent = u_accent;
    vec3 tintGlow = u_glow;
    if (u_state == 7) {
        tintPrimary = u_error;
        tintAccent = mix(u_error, vec3(1.0), 0.3);
        tintGlow = u_error;
    } else if (u_state == 5) {
        tintPrimary = u_warn;
        tintAccent = mix(u_warn, vec3(1.0), 0.35);
        tintGlow = u_warn;
    }

    // Soft ambient backdrop glow
    float r2 = dot(uv, uv);
    col += tintPrimary * exp(-r2 * 1.9) * (0.14 + u_rms * 0.22);

    vec3 ro = vec3(0.0, 0.0, 2.35);
    vec3 rd = normalize(vec3(uv, -1.65));

    float t = 0.0;
    float d = 0.0;
    bool hit = false;
    for (int i = 0; i < 56; i++) {
        vec3 p = ro + rd * t;
        d = mapScene(p);
        if (d < 0.002) {
            hit = true;
            break;
        }
        if (t > 4.2) break;
        t += d * 0.85;
    }

    if (hit) {
        vec3 p = ro + rd * t;
        vec3 n = calcNormal(p);
        vec3 v = -rd;
        float fresnel = pow(1.0 - max(dot(n, v), 0.0), 2.8);

        // Two crisp studio specular highlights for liquid-glass look
        vec3 l1 = normalize(vec3(-0.65, 0.80, 0.75));
        vec3 l2 = normalize(vec3(0.75, -0.55, 0.55));
        vec3 h1 = normalize(l1 + v);
        vec3 h2 = normalize(l2 + v);
        float spec1 = pow(max(dot(n, h1), 0.0), 64.0);
        float spec2 = pow(max(dot(n, h2), 0.0), 32.0);

        // Internal volumetric silk waves / stardust
        float wave1 = sin(p.y * 5.5 + sin(p.x * 3.5 + u_time * 1.7) * 1.6 + u_time * 1.2);
        float wave2 = cos(p.x * 4.8 - sin(p.z * 3.2 - u_time * 1.4) * 1.4);
        float ribbon = smoothstep(0.55, 0.98, abs(wave1 * 0.6 + wave2 * 0.4));

        // Thinking mode: warm-amber + violet intersecting energy ribbons inside dark glass
        vec3 innerCol = mix(tintPrimary * 0.25, tintAccent * 0.85, ribbon * (0.65 + u_mid * 0.5));
        if (u_state == 3 || u_state == 2) {
            vec3 warmEnergy = vec3(0.98, 0.55, 0.28);
            float silk = exp(-abs(p.y + 0.15 * sin(p.x * 3.2 + u_time * 2.2)) * 12.0);
            innerCol = mix(innerCol, warmEnergy, silk * 0.85);
        }

        // Speaking mode: shimmering internal stardust particles
        if (u_state == 4) {
            float dust = pow(max(0.0, sin(p.x * 18.0 + u_time * 3.0) * cos(p.y * 19.0 - u_time * 2.5) * sin(p.z * 17.0)), 4.0);
            innerCol += tintGlow * dust * (0.9 + u_high * 1.6);
        }

        // Glass body + Fresnel rim + crisp speculars
        vec3 glassCol = mix(u_bg * 0.6 + innerCol * 0.85, tintGlow, fresnel * 0.92);
        glassCol += vec3(1.0) * (spec1 * 0.95 + spec2 * 0.35);
        glassCol += tintAccent * fresnel * (0.45 + u_rms * 0.65);

        col = glassCol;
    }

    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
"""


class VoiceOrbWidget(QOpenGLWidget):
    """
    Modular, hardware-accelerated 3D GLSL shader Luna Voice Orb.
    Includes automatic QPainter fallback if an environment lacks OpenGL shaders.
    """

    def __init__(self, audio_analyzer: Optional[AudioAnalyzer] = None, parent=None):
        super().__init__(parent)
        fmt = self.format()
        fmt.setSwapInterval(0)
        self.setFormat(fmt)
        self.audio_analyzer = audio_analyzer
        self._state = OrbState.IDLE
        self._phase = 0.0
        self._rms = 0.0
        self._low = 0.0
        self._mid = 0.0
        self._high = 0.0
        self._interrupt_flash = 0.0
        self._active = False

        self._program: Optional[QOpenGLShaderProgram] = None
        self._vbo: Optional[QOpenGLBuffer] = None
        self._vao: Optional[QOpenGLVertexArrayObject] = None
        self._gl = None
        self._gl_ready = False
        self._gl_failed = False

        self.setMinimumSize(220, 220)

        self._timer = QTimer(self)
        self._timer.setInterval(20)  # ~50 FPS smooth GLSL rendering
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
            OrbState.IDLE: 0.018,
            OrbState.LISTENING: 0.032 + self._rms * 0.04,
            OrbState.TRANSCRIBING: 0.045,
            OrbState.THINKING: 0.040,
            OrbState.SPEAKING: 0.045 + self._rms * 0.06,
            OrbState.INTERRUPTED: 0.06,
            OrbState.REFLECTING: 0.014,
            OrbState.ERROR: 0.018,
        }
        self._phase += speed_map.get(self._state, 0.02)
        if self._interrupt_flash > 0.0:
            self._interrupt_flash = max(0.0, self._interrupt_flash - 0.06)
        self.update()

    def initializeGL(self) -> None:
        try:
            import struct

            prog = QOpenGLShaderProgram(self)
            if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERT_SHADER):
                raise RuntimeError(prog.log())
            if not prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAG_SHADER):
                raise RuntimeError(prog.log())
            if not prog.link():
                raise RuntimeError(prog.log())

            vao = QOpenGLVertexArrayObject(self)
            vao.create()
            vao.bind()

            vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            vbo.create()
            vbo.bind()
            quad = struct.pack("8f", -1.0, -1.0, 1.0, -1.0, -1.0, 1.0, 1.0, 1.0)
            vbo.allocate(quad, len(quad))

            loc = prog.attributeLocation("aPos")
            prog.enableAttributeArray(loc)
            prog.setAttributeBuffer(loc, 0x1406, 0, 2, 0)  # GL_FLOAT

            vbo.release()
            vao.release()

            self._program = prog
            self._vbo = vbo
            self._vao = vao
            prof = QOpenGLVersionProfile()
            prof.setVersion(2, 1)
            self._gl = QOpenGLVersionFunctionsFactory.get(prof, self.context())
            if self._gl is None:
                raise RuntimeError("QOpenGLFunctions_2_1 unavailable")
            self._gl_ready = True
        except Exception as e:
            print(f"VoiceOrb GLSL init fallback ({e})")
            self._gl_failed = True
            self._gl_ready = False

    def paintGL(self) -> None:
        if not self._gl_ready or self._program is None or self._gl is None:
            return
        f = self._gl
        dpr = self.devicePixelRatioF()
        w = max(1, int(self.width() * dpr))
        h = max(1, int(self.height() * dpr))
        f.glViewport(0, 0, w, h)

        tokens = get_active_theme_tokens()
        f.glClearColor(tokens.bg.redF(), tokens.bg.greenF(), tokens.bg.blueF(), 1.0)
        f.glClear(0x00004000)  # GL_COLOR_BUFFER_BIT

        state_idx = OrbState.ALL.index(self._state) if self._state in OrbState.ALL else 0

        self._program.bind()
        self._program.setUniformValue("u_res", float(w), float(h))
        self._program.setUniformValue("u_time", float(self._phase))
        self._program.setUniformValue("u_state", int(state_idx))
        self._program.setUniformValue("u_rms", float(self._rms))
        self._program.setUniformValue("u_low", float(self._low))
        self._program.setUniformValue("u_mid", float(self._mid))
        self._program.setUniformValue("u_high", float(self._high))

        for uname, col in (
            ("u_bg", tokens.bg),
            ("u_primary", tokens.primary),
            ("u_accent", tokens.accent),
            ("u_glow", tokens.glow),
            ("u_warn", tokens.warn),
            ("u_error", tokens.error),
        ):
            self._program.setUniformValue(uname, col.redF(), col.greenF(), col.blueF())

        if self._vao is not None:
            self._vao.bind()
        f.glDrawArrays(0x0005, 0, 4)  # GL_TRIANGLE_STRIP
        if self._vao is not None:
            self._vao.release()
        self._program.release()

    def paintEvent(self, event) -> None:
        if not self._gl_failed:
            super().paintEvent(event)
            return
        # Software fallback only if OpenGL shader compilation failed
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = get_active_theme_tokens()
        p.fillRect(self.rect(), tokens.bg)
        cx, cy = self.width() * 0.5, self.height() * 0.5
        r = min(self.width(), self.height()) * 0.28 * (1.0 + self._rms * 0.15)
        grad = QRadialGradient(cx, cy, r)
        grad.setColorAt(0.0, tokens.glow)
        grad.setColorAt(0.6, tokens.primary)
        grad.setColorAt(1.0, tokens.surface2)
        p.setPen(QPen(tokens.accent, 2.0))
        p.setBrush(QBrush(grad))
        p.drawEllipse(QPointF(cx, cy), r, r)
        p.end()
