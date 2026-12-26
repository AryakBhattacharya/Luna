from __future__ import annotations

import math
from typing import List, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from engine.evolution_dashboard_service import (
    DerivedAttribute,
    EvolutionDashboardService,
    EvolutionDashboardSnapshot,
)
from ui.components.theme_tokens import get_active_theme_tokens


class RadarChartWidget(QWidget):
    """6-axis Radar / Spider chart for Luna's derived companion attributes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._attributes: List[DerivedAttribute] = []
        self.setMinimumSize(260, 260)

    def set_attributes(self, attributes: List[DerivedAttribute]) -> None:
        self._attributes = list(attributes or [])
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = get_active_theme_tokens()

        w, h = self.width(), self.height()
        cx, cy = w * 0.5, h * 0.5
        radius = min(w, h) * 0.34
        n = len(self._attributes) or 6

        # Concentric grid rings (25%, 50%, 75%, 100%)
        grid_pen = QPen(tokens.border, 1.0)
        p.setPen(grid_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for level in (0.25, 0.5, 0.75, 1.0):
            poly = QPolygonF()
            r_lvl = radius * level
            for i in range(n):
                ang = -math.pi / 2.0 + (i / float(n)) * math.tau
                poly.append(QPointF(cx + math.cos(ang) * r_lvl, cy + math.sin(ang) * r_lvl))
            p.drawPolygon(poly)

        # Axis spokes & labels
        label_font = QFont(self.font())
        label_font.setPointSize(8)
        label_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(label_font)

        for i in range(n):
            ang = -math.pi / 2.0 + (i / float(n)) * math.tau
            ex = cx + math.cos(ang) * radius
            ey = cy + math.sin(ang) * radius
            p.setPen(grid_pen)
            p.drawLine(QPointF(cx, cy), QPointF(ex, ey))

            if i < len(self._attributes):
                attr = self._attributes[i]
                lx = cx + math.cos(ang) * (radius + 24)
                ly = cy + math.sin(ang) * (radius + 18)
                p.setPen(tokens.text_secondary)
                rect = QRectF(lx - 48, ly - 10, 96, 20)
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, attr.name)

        if not self._attributes:
            p.end()
            return

        # Attribute polygon
        data_poly = QPolygonF()
        for i, attr in enumerate(self._attributes):
            val = (attr.score / 100.0) if (attr.sufficient_data and attr.score is not None) else 0.12
            ang = -math.pi / 2.0 + (i / float(n)) * math.tau
            r_val = radius * max(0.05, min(1.0, val))
            data_poly.append(QPointF(cx + math.cos(ang) * r_val, cy + math.sin(ang) * r_val))

        fill_col = QColor(tokens.primary)
        fill_col.setAlpha(68)
        stroke_col = QColor(tokens.accent)
        p.setBrush(QBrush(fill_col))
        p.setPen(QPen(stroke_col, 2.0))
        p.drawPolygon(data_poly)

        # Vertex nodes
        p.setBrush(QBrush(tokens.glow))
        p.setPen(Qt.PenStyle.NoPen)
        for pt in data_poly:
            p.drawEllipse(pt, 3.8, 3.8)

        p.end()


class EvolutionHistoryWidget(QWidget):
    """Compact timeline sparkline of recent interaction resistance & completions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._series = []
        self.setMinimumHeight(90)
        self.setMaximumHeight(110)

    def set_series(self, series: list) -> None:
        self._series = list(series or [])
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = get_active_theme_tokens()
        w, h = self.width(), self.height()

        p.setPen(QPen(tokens.border, 1.0))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 8, 8)

        if len(self._series) < 2:
            p.setPen(tokens.text_secondary)
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Insufficient interaction history yet.")
            p.end()
            return

        pad_x, pad_y = 14, 14
        usable_w = max(10, w - pad_x * 2)
        usable_h = max(10, h - pad_y * 2)

        path = QPainterPath()
        pts = []
        n = len(self._series)
        for idx, item in enumerate(self._series):
            x = pad_x + (idx / float(max(1, n - 1))) * usable_w
            # Plot engagement/smoothness (1 - resistance)
            val = max(0.0, min(1.0, 1.0 - float(item.get("resistance", 0.2))))
            y = pad_y + (1.0 - val) * usable_h
            pts.append((QPointF(x, y), bool(item.get("completed"))))
            if idx == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)

        p.setPen(QPen(tokens.primary, 2.0))
        p.drawPath(path)

        for pt, completed in pts:
            p.setBrush(QBrush(tokens.success if completed else tokens.accent))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(pt, 3.0, 3.0)

        p.end()


class EvolutionDashboardWorkspace(QWidget):
    """
    Observational RPG-inspired Evolution Profile & Personality Dashboard.
    Connected directly to EvolutionDashboardService (read-only).
    """

    def __init__(self, service: EvolutionDashboardService, parent=None):
        super().__init__(parent)
        self.service = service

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        container = QWidget()
        scroll.setWidget(container)
        self.main_l = QVBoxLayout(container)
        self.main_l.setContentsMargins(24, 20, 24, 24)
        self.main_l.setSpacing(16)

        # Header
        hdr = QHBoxLayout()
        title_col = QVBoxLayout()
        title_lbl = QLabel("Luna Evolution Profile")
        title_lbl.setStyleSheet("font-size: 15pt; font-weight: 700; background: transparent;")
        self.stage_lbl = QLabel("Stage: —")
        self.stage_lbl.setStyleSheet("color: #A6A8BC; font-size: 9.5pt; background: transparent;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.stage_lbl)
        hdr.addLayout(title_col, 1)

        self.refresh_btn = QPushButton("↻ Refresh")
        self.refresh_btn.setObjectName("secondaryBtn")
        self.refresh_btn.clicked.connect(self.refresh)
        hdr.addWidget(self.refresh_btn)
        self.main_l.addLayout(hdr)

        # Top row: Radar Chart + Primary Character Attributes
        top_row = QHBoxLayout()
        top_row.setSpacing(16)

        radar_card = QFrame()
        radar_card.setObjectName("composerBox")
        rc_l = QVBoxLayout(radar_card)
        rc_l.setContentsMargins(14, 14, 14, 14)
        rc_hdr = QLabel("Attribute Matrix")
        rc_hdr.setStyleSheet("font-weight: 600; font-size: 10.5pt; background: transparent;")
        rc_l.addWidget(rc_hdr)
        self.radar = RadarChartWidget()
        rc_l.addWidget(self.radar, 1)
        top_row.addWidget(radar_card, 2)

        attrs_card = QFrame()
        attrs_card.setObjectName("composerBox")
        ac_l = QVBoxLayout(attrs_card)
        ac_l.setContentsMargins(14, 14, 14, 14)
        ac_hdr = QLabel("Derived Companion Attributes")
        ac_hdr.setStyleSheet("font-weight: 600; font-size: 10.5pt; background: transparent;")
        ac_l.addWidget(ac_hdr)
        self.attrs_grid = QGridLayout()
        self.attrs_grid.setSpacing(10)
        ac_l.addLayout(self.attrs_grid)
        top_row.addWidget(attrs_card, 3)

        self.main_l.addLayout(top_row)

        # Middle row: Evolution Engine Raw Stats + Pattern Interpreter
        mid_row = QHBoxLayout()
        mid_row.setSpacing(16)

        evo_card = QFrame()
        evo_card.setObjectName("composerBox")
        self.evo_l = QVBoxLayout(evo_card)
        self.evo_l.setContentsMargins(14, 14, 14, 14)
        self.evo_l.setSpacing(8)
        evo_hdr = QLabel("Evolution Engine (Persisted Traits)")
        evo_hdr.setStyleSheet("font-weight: 600; font-size: 10.5pt; background: transparent;")
        self.evo_l.addWidget(evo_hdr)
        self.evo_rows = QVBoxLayout()
        self.evo_rows.setSpacing(6)
        self.evo_l.addLayout(self.evo_rows)
        mid_row.addWidget(evo_card, 3)

        pat_card = QFrame()
        pat_card.setObjectName("composerBox")
        pat_l = QVBoxLayout(pat_card)
        pat_l.setContentsMargins(14, 14, 14, 14)
        pat_l.setSpacing(8)
        pat_hdr = QLabel("Pattern Interpreter & Memory")
        pat_hdr.setStyleSheet("font-weight: 600; font-size: 10.5pt; background: transparent;")
        pat_l.addWidget(pat_hdr)
        self.pat_rows = QVBoxLayout()
        self.pat_rows.setSpacing(6)
        pat_l.addLayout(self.pat_rows)
        pat_l.addStretch()
        mid_row.addWidget(pat_card, 2)

        self.main_l.addLayout(mid_row)

        # Bottom: Evolution History & Recent Events
        hist_card = QFrame()
        hist_card.setObjectName("composerBox")
        hist_l = QVBoxLayout(hist_card)
        hist_l.setContentsMargins(14, 14, 14, 14)
        hist_l.setSpacing(8)
        hist_hdr = QLabel("Evolution History & Recent Events")
        hist_hdr.setStyleSheet("font-weight: 600; font-size: 10.5pt; background: transparent;")
        hist_l.addWidget(hist_hdr)
        self.history_chart = EvolutionHistoryWidget()
        hist_l.addWidget(self.history_chart)
        self.events_lbl = QLabel("")
        self.events_lbl.setWordWrap(True)
        self.events_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
        hist_l.addWidget(self.events_lbl)
        self.main_l.addWidget(hist_card)

        self.refresh()

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                EvolutionDashboardWorkspace._clear_layout(item.layout())

    def refresh(self) -> None:
        snap: EvolutionDashboardSnapshot = self.service.get_snapshot()
        self.stage_lbl.setText(
            f"Stage: {snap.relationship_stage}  ·  {snap.stage_criteria}"
        )
        self.radar.set_attributes(snap.attributes)

        # Populate Derived Attributes Grid
        self._clear_layout(self.attrs_grid)
        for idx, attr in enumerate(snap.attributes):
            cell = QWidget()
            cell_l = QVBoxLayout(cell)
            cell_l.setContentsMargins(6, 6, 6, 6)
            cell_l.setSpacing(4)

            row = QHBoxLayout()
            name_lbl = QLabel(attr.name)
            name_lbl.setStyleSheet("font-weight: 600; background: transparent;")
            val_txt = f"{attr.score:.0f}/100 ({attr.grade})" if attr.sufficient_data and attr.score is not None else "Insufficient data"
            val_lbl = QLabel(val_txt)
            val_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
            row.addWidget(name_lbl)
            row.addStretch()
            row.addWidget(val_lbl)
            cell_l.addLayout(row)

            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(round(attr.score)) if attr.sufficient_data and attr.score is not None else 0)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            cell_l.addWidget(bar)

            desc_lbl = QLabel(attr.description)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet("color: #A6A8BC; font-size: 8pt; background: transparent;")
            cell_l.addWidget(desc_lbl)

            self.attrs_grid.addWidget(cell, idx // 2, idx % 2)

        # Populate Evolution Engine Raw Fields
        self._clear_layout(self.evo_rows)
        float_fields = [
            ("dominance_level", "Dominance"),
            ("trust_level", "Trust"),
            ("recent_resistance_level", "Resistance"),
            ("directive_success_rate", "Directive Success"),
            ("pattern_confidence_global", "Pattern Confidence"),
            ("warmth_recovery_rate", "Warmth Recovery"),
            ("self_doubt_trigger_rate", "Self-Doubt Trigger"),
            ("ambiguity_stall_probability", "Ambiguity Stall"),
            ("insight_receptiveness", "Insight Receptiveness"),
        ]
        for key, label in float_fields:
            if key not in snap.evolution_state:
                continue
            val = float(snap.evolution_state.get(key, 0.0))
            r = QHBoxLayout()
            lbl = QLabel(f"{label} ({key})")
            lbl.setStyleSheet("font-size: 9pt; background: transparent;")
            num = QLabel(f"{val:.3f}")
            num.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
            r.addWidget(lbl)
            r.addStretch()
            r.addWidget(num)
            self.evo_rows.addLayout(r)

            b = QProgressBar()
            b.setRange(0, 100)
            b.setValue(int(max(0, min(100, round(val * 100)))))
            b.setTextVisible(False)
            b.setFixedHeight(5)
            self.evo_rows.addWidget(b)

        # Boolean & integer fields
        proactive_on = bool(snap.evolution_state.get("proactivity_enabled", False))
        press_on = bool(snap.evolution_state.get("responds_to_pressure", True))
        days = int(snap.evolution_state.get("interaction_days", 0))
        meta_lbl = QLabel(
            f"Proactivity: {'Enabled' if proactive_on else 'Disabled'}   ·   "
            f"Responds to Pressure: {'Yes' if press_on else 'No'}   ·   "
            f"Interaction Days: {days}"
        )
        meta_lbl.setStyleSheet("color: #A6A8BC; font-size: 8.5pt; padding-top: 4px; background: transparent;")
        self.evo_rows.addWidget(meta_lbl)

        # Populate Pattern Interpreter & Memory Counters
        self._clear_layout(self.pat_rows)
        counters = [
            ("Conversations", snap.pattern_memory.get("conversation_count", 0)),
            ("Total Interactions", snap.total_interactions),
            ("Directive Follow-Through", snap.pattern_memory.get("directive_follow_through", 0)),
            ("Insight Acceptance", snap.pattern_memory.get("insight_acceptance", 0)),
            ("Avoidance Patterns", snap.pattern_memory.get("avoidance_patterns", 0)),
            ("Chat Sessions", snap.total_sessions),
            ("User Facts", snap.total_facts),
            ("Memory Evidence", snap.total_evidence),
        ]
        for label, val in counters:
            r = QHBoxLayout()
            l1 = QLabel(label)
            l1.setStyleSheet("font-size: 9pt; background: transparent;")
            l2 = QLabel(str(val))
            l2.setStyleSheet("font-weight: 600; font-size: 9.5pt; background: transparent;")
            r.addWidget(l1)
            r.addStretch()
            r.addWidget(l2)
            self.pat_rows.addLayout(r)

        # History Chart & Events
        self.history_chart.set_series(snap.history_series)
        if snap.recent_events:
            lines = []
            for ev in snap.recent_events[:5]:
                ts = str(ev.get("timestamp", ""))[:19].replace("T", " ")
                itype = ev.get("interaction_type", "conversation")
                res = float(ev.get("user_resistance_level", 0.2))
                is_comp = (
                    bool(ev["interaction_completed"])
                    if "interaction_completed" in ev
                    else bool(ev.get("action_completed"))
                )
                ev_status = ev.get("status") or ("completed" if is_comp else "incomplete")
                lines.append(f"• {ts} [{itype}] status={ev_status}, completed={is_comp}, resistance={res:.2f}")
            self.events_lbl.setText("\n".join(lines))
        else:
            self.events_lbl.setText("No recorded evolution events yet.")
