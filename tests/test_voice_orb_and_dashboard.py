import os
import sys
import unittest
from unittest.mock import MagicMock

import numpy as np
from PyQt6.QtWidgets import QApplication

from audio.audio_telemetry import AudioAnalyzer
from engine.evolution_dashboard_service import EvolutionDashboardService
from ui.components.evolution_dashboard import EvolutionDashboardWorkspace, RadarChartWidget
from ui.components.theme_tokens import get_active_theme_tokens
from ui.components.voice_orb import OrbState, VoiceOrbWidget
from ui.components.voice_stage import VoiceStageWorkspace
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestVoiceOrbAndDashboard(unittest.TestCase):
    def test_audio_analyzer_fft_bands(self):
        sr = 16000
        t = np.linspace(0, 0.05, int(sr * 0.05), endpoint=False, dtype=np.float32)

        low_wave = 0.25 * np.sin(2 * np.pi * 120.0 * t)
        mid_wave = 0.25 * np.sin(2 * np.pi * 1000.0 * t)
        high_wave = 0.25 * np.sin(2 * np.pi * 4000.0 * t)

        f_low = AudioAnalyzer.analyze_chunk(low_wave, sr)
        f_mid = AudioAnalyzer.analyze_chunk(mid_wave, sr)
        f_high = AudioAnalyzer.analyze_chunk(high_wave, sr)

        self.assertGreater(f_low.low, f_low.mid)
        self.assertGreater(f_mid.mid, f_mid.low)
        self.assertGreater(f_high.high, f_high.low)
        self.assertGreater(f_low.rms, 0.1)

        az = AudioAnalyzer(smoothing=0.5)
        pushed = az.push_chunk(mid_wave, sr)
        self.assertGreater(pushed.mid, 0.0)
        decayed = az.decay(0.5)
        self.assertLess(decayed.mid, pushed.mid)

    def test_voice_orb_states_and_stage_lifecycle(self):
        az = AudioAnalyzer()
        stage = VoiceStageWorkspace(audio_analyzer=az)
        stage.resize(640, 520)

        for st in OrbState.ALL:
            stage.set_orb_state(st, st.title())
            self.assertEqual(stage.orb.get_state(), st)

        stage.set_stage_active(True)
        self.assertTrue(stage.orb._timer.isActive())
        stage.set_stage_active(False)
        self.assertFalse(stage.orb._timer.isActive())

        # Render smoke test
        pix = stage.grab()
        self.assertFalse(pix.isNull())
        tokens = get_active_theme_tokens()
        self.assertTrue(tokens.primary.isValid())

    def test_evolution_dashboard_service_and_ui(self):
        cm = MagicMock()
        cm.state = {
            "dominance_level": 0.55,
            "trust_level": 0.62,
            "recent_resistance_level": 0.18,
            "directive_success_rate": 0.70,
            "pattern_confidence_global": 0.48,
            "warmth_recovery_rate": 0.68,
            "self_doubt_trigger_rate": 0.35,
            "ambiguity_stall_probability": 0.40,
            "insight_receptiveness": 0.65,
            "interaction_days": 4,
            "responds_to_pressure": True,
            "proactivity_enabled": True,
        }
        cm.pattern_memory = {
            "conversation_count": 16,
            "directive_follow_through": 6,
            "insight_acceptance": 4,
            "avoidance_patterns": 1,
        }
        cm.dynamic_state_manager.snapshot.return_value = {
            "curiosity_level": 0.72,
            "engagement_level": 0.68,
            "proactivity_eligibility": True,
        }
        cm.memory_store = MemoryStore(":memory:")
        cm.event_logger.log_path = "__nonexistent_log__.json"

        svc = EvolutionDashboardService(cm)
        snap = svc.get_snapshot()
        self.assertEqual(len(snap.attributes), 6)
        self.assertTrue(all(a.sufficient_data and a.score is not None for a in snap.attributes))
        self.assertEqual(snap.relationship_stage, "Proactive Partner")

        dash = EvolutionDashboardWorkspace(svc)
        dash.resize(900, 700)
        pix = dash.grab()
        self.assertFalse(pix.isNull())

        # Insufficient data handling
        cm.pattern_memory["conversation_count"] = 0
        snap_empty = svc.get_snapshot()
        self.assertTrue(all(not a.sufficient_data and a.score is None for a in snap_empty.attributes))


if __name__ == "__main__":
    unittest.main()
