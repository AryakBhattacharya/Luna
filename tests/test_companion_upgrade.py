import json
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from audio.speech_prep import SpeechPrepPipeline
from audio.stt import SpeechToText
from audio.tts import TextToSpeech, _compute_edge_prosody
from audio.voice_profiles import VoiceProfile, VoiceProfileManager
from engine.cognitive_engine import (
    DeepLayer,
    ReflectionLayer,
    SpeechSegment,
    SurfaceLayer,
    parse_speech_segments,
)
from engine.conversation_manager import ConversationManager
from engine.dynamic_state import DynamicStateManager
from engine.proactivity_manager import CompanionProactivityManager
from utils.memory_store import MemoryStore


class TestCompanionUpgrade(unittest.TestCase):
    def test_dynamic_state_and_evolution_directives(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dyn.json")
            mgr = DynamicStateManager(state_path=path)
            evo = {
                "dominance_level": 0.72,
                "trust_level": 0.7,
                "recent_resistance_level": 0.2,
                "directive_success_rate": 0.68,
                "proactivity_enabled": True,
                "warmth_recovery_rate": 0.65,
            }
            ds = mgr.update_from_turn("Why do you think this architecture works better?", evo, surface_intent="question")
            self.assertEqual(ds.current_mood, "curious")
            self.assertEqual(ds.interaction_intent, "explore")
            self.assertTrue(ds.proactivity_eligibility)

            directives = mgr.build_behavioral_directives(evo, ["User responds well to clear directives."])
            self.assertIn("Familiarity is high", directives)
            self.assertIn("Assertiveness is high", directives)
            self.assertIn("mood=curious", directives)

            # Reload persistence
            mgr2 = DynamicStateManager(state_path=path)
            self.assertEqual(mgr2.state.current_mood, "curious")

    def test_surface_layer_and_speech_segments(self):
        surface = SurfaceLayer()
        # Unfinished fragment in voice mode
        d1 = surface.evaluate("Wait I think and", voice_mode=True)
        self.assertEqual(d1.status, "unfinished")

        # Longer voice turn produces non-duplicative acknowledgement
        d2 = surface.evaluate(
            "I have been thinking about whether we should refactor the entire database layer before adding new features",
            voice_mode=True,
        )
        self.assertEqual(d2.status, "ok")
        self.assertEqual(d2.mode, "say+think")
        self.assertTrue(len(d2.acknowledgement) > 0)

        # Segment parsing strips tags for display and preserves emotion/register for TTS
        raw = "[warm:curious]Wait, really? [casual:amused]That actually makes a lot of sense!"
        clean, segs = parse_speech_segments(raw)
        self.assertEqual(clean, "Wait, really? That actually makes a lot of sense!")
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0].register, "warm")
        self.assertEqual(segs[0].emotion, "curious")
        self.assertEqual(segs[1].emotion, "amused")

    def test_deep_layer_prompt_context_and_interruption(self):
        msgs = DeepLayer.build_messages(
            core_identity="You are Luna.",
            behavioral_directives="Dynamic Companion State: mood=focused",
            history=[{"role": "user", "content": "hi"}],
            user_input="Wait, what about option B?",
            memories_block="Relevant Conversational Memories:\n- [yesterday] User said: \"I prefer local models\"",
            voice_mode=True,
            surface_blurt="Hmm, let me think about that.",
            interrupted_speech="we could start with option A",
        )
        sys_prompt = msgs[0]["content"]
        self.assertIn("You are Luna.", sys_prompt)
        self.assertIn("Dynamic Companion State", sys_prompt)
        self.assertIn("I prefer local models", sys_prompt)
        self.assertIn("Hmm, let me think about that.", sys_prompt)
        self.assertIn("we could start with option A", sys_prompt)

    def test_reflection_and_evidence_memory_retrieval(self):
        store = MemoryStore(":memory:")
        sid = store.create_session("Test")
        store.add_memory_evidence(sid, "I always build my AI tools in Python with SQLite.", topic="tech stack", confidence=0.9)
        # Duplicate normalized quote should not fail or duplicate
        store.add_memory_evidence(sid, "I always build my AI tools in Python with SQLite", topic="tech stack", confidence=0.95)
        self.assertEqual(len(store.list_memory_evidence()), 1)

        mem_block = store.retrieve_relevant_memories("Which Python database did I say I use?", session_id=sid)
        self.assertIn("Python with SQLite", mem_block)

        # ReflectionLayer.reflect_sync with mocked LLM
        mock_llm = MagicMock()
        mock_llm.generate_response.return_value = json.dumps({
            "active_topic": "voice latency",
            "pending_follow_up": "Did the Silero VAD change feel snappier?",
            "observation": "User cares strongly about low-latency voice UX.",
            "mood_hint": "curious",
            "evidence_quote": "Low latency voice matters more than fancy visuals to me.",
            "insight_acknowledged": True,
            "user_resistance": 0.1,
        })
        dyn = DynamicStateManager(state_path=":memory:")
        ref = ReflectionLayer()
        out = ref.reflect_sync(
            mock_llm,
            "Low latency voice matters more than fancy visuals to me.",
            "Agreed—responsiveness comes first.",
            dynamic_state_mgr=dyn,
            memory_store=store,
            session_id=sid,
        )
        self.assertEqual(out["active_topic"], "voice latency")
        self.assertEqual(dyn.state.active_topic, "voice latency")
        self.assertEqual(dyn.state.pending_follow_up, "Did the Silero VAD change feel snappier?")
        self.assertEqual(len(store.list_memory_evidence()), 2)

    def test_tts_prosody_and_barge_in_context(self):
        rate, pitch = _compute_edge_prosody(emotion="excited", register="casual", intensity=0.8, speed=1.0)
        self.assertTrue(rate.startswith("+"))
        self.assertTrue(pitch.startswith("+"))

        tts = TextToSpeech(use_voice_cloning=False)
        with patch.object(tts, "_synthesize_to_pcm", return_value=(np.zeros(8000, dtype=np.float32), 16000)), \
             patch.object(tts, "_play_pcm_interruptible", side_effect=[True, False]):
            sess = tts.create_session()
            sess.push(SpeechSegment("First complete sentence.", emotion="warm", register="casual", pause_after=0.01))
            sess.push(SpeechSegment("Second sentence that gets interrupted mid way.", emotion="curious", register="casual", pause_after=0.01))
            time.sleep(0.15)
            sess.interrupt()
            sess.finish()
            spoken, tail = sess.get_interruption_context()
            self.assertTrue(sess.was_interrupted())
            self.assertIn("First complete sentence.", spoken)
            self.assertIn("interrupted mid way.", tail)

    def test_proactivity_manager_gates_and_dedup(self):
        pm = CompanionProactivityManager(frequency="high")
        pm._last_user_ts = time.monotonic() - 200.0
        evo = {"proactivity_enabled": True}
        dyn = {"proactivity_eligibility": True, "pending_follow_up": "How did the build go?", "active_topic": "build"}
        self.assertTrue(pm.can_initiate(evo, dyn, is_busy=False))
        self.assertFalse(pm.can_initiate(evo, dyn, is_busy=True))
        self.assertFalse(pm.can_initiate({"proactivity_enabled": False}, dyn, is_busy=False))

    def test_voice_profiles_and_speech_prep_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "voice_profiles.json")
            mgr = VoiceProfileManager(config_path=cfg)
            profiles = mgr.list_profiles()
            ids = {p.id for p in profiles}
            self.assertIn("kokoro_heart", ids)
            self.assertIn("edge_ava", ids)
            self.assertIn("xtts_maddie", ids)
            self.assertIn("xtts_starling", ids)
            expected_default = "kokoro_heart" if mgr._has_local_kokoro() else "edge_ava"
            self.assertEqual(mgr.get_default_profile().id, expected_default)

            # Add, switch, and remove custom profile
            mgr.add_profile(VoiceProfile(id="custom_test", name="Custom", engine="edge_tts", voice_id="en-US-AriaNeural"))
            self.assertTrue(mgr.set_default("custom_test"))
            self.assertEqual(mgr.get_default_profile().id, "custom_test")
            self.assertTrue(mgr.remove_profile("custom_test"))
            self.assertNotIn("custom_test", {p.id for p in mgr.list_profiles()})

        # Multi-emotion sentence transitions in a single response
        clean, segs = SpeechPrepPipeline.prepare(
            "Hmm, let me think about that. Wait, why did you pick that? That is amazing!",
            engine_capabilities={"rate_prosody": True, "pitch_prosody": True},
        )
        self.assertEqual(len(segs), 3)
        self.assertEqual(segs[0].emotion, "thoughtful")
        self.assertEqual(segs[1].emotion, "curious")
        self.assertEqual(segs[2].emotion, "excited")
        self.assertIn("pitch", segs[0].applied_controls)

        # Engine without pitch support reports honestly
        _, xtts_segs = SpeechPrepPipeline.prepare(
            "Testing honest capabilities.",
            engine_capabilities={"rate_prosody": True, "pitch_prosody": False},
        )
        self.assertNotIn("pitch", xtts_segs[0].applied_controls)

    def test_hybrid_semantic_memory_paraphrase(self):
        store = MemoryStore(":memory:")
        s1 = store.create_session("Project")
        store.add_memory_evidence(
            s1,
            "I am developing an AI companion in Python.",
            topic="companion project",
            confidence=0.9,
        )
        # Paraphrased query without exact keyword 'companion' or 'developing'
        s2 = store.create_session("Follow-up")
        res = store.retrieve_relevant_memories("How is my assistant app going?", session_id=s2)
        self.assertIn("AI companion in Python", res)

    def test_latency_benchmarks(self):
        surface = SurfaceLayer()
        t0 = time.perf_counter()
        surface.evaluate("What do you think about structuring the cognitive loop this way?", voice_mode=True)
        surface_ms = (time.perf_counter() - t0) * 1000.0

        store = MemoryStore(":memory:")
        sid = store.create_session("Bench")
        for i in range(50):
            store.add_memory_evidence(sid, f"Sample user memory number {i} about python architecture.", topic="python")
        t1 = time.perf_counter()
        _ = store.retrieve_relevant_memories("python architecture", session_id=sid)
        mem_ms = (time.perf_counter() - t1) * 1000.0

        print(f"\n[BENCHMARK] SurfaceLayer={surface_ms:.2f}ms | MemoryRetrieval(50ev)={mem_ms:.2f}ms")
        self.assertLess(surface_ms, 50.0)
        self.assertLess(mem_ms, 100.0)


if __name__ == "__main__":
    unittest.main()
