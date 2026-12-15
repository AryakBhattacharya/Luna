import os
import tempfile
import unittest

from services.generation_logger import GenerationLogEntry, GenerationLogger, sanitize_payload
from services.media_controller import MediaController, classify_media_intent
from services.media_job_store import MediaJobStore
from services.model_registry import classify_checkpoint, select_best_model
from services.prompt_fidelity import validate_image_fidelity
from services.prompt_intelligence import ReferenceImageSpec, process_media_request
from services.scene_understanding import (
    build_composition_negatives,
    extract_scene_plan_deterministic,
    render_spatial_scene_prompt,
)
from services.style_system import IMAGE_STYLES, VIDEO_STYLES, get_style_preset, map_image_style_to_video
from utils.memory_store import MemoryStore, generate_conversation_title


SAMPLE_INSTALLED_IMAGES = [
    ("sdxl", "animagineXLV31_v31.safetensors"),
    ("sdxl", "juggernautXL_v8Rundiffusion.safetensors"),
    ("sdxl", "realvisxlV50_v50Bakedvae.safetensors"),
    ("sdxl", "realvisxlV50_v50LightningBakedvae.safetensors"),
]


class TestMediaIntelligenceAndPersistence(unittest.TestCase):
    def test_photorealistic_routing_never_picks_anime(self):
        req = process_media_request(
            "Create a photorealistic photograph of an elephant standing on a circus ball.",
            media_type="image",
            prompt_mode="Direct",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        self.assertEqual(req.applied_style.id, "photorealistic")
        self.assertIsNotNone(req.selected_model)
        self.assertEqual(req.selected_model.style_family, "photorealistic")
        self.assertIn("realvisxl", req.selected_model.model_id.lower())
        self.assertNotIn("anime", req.processed_prompt.lower())
        self.assertIn("anime", req.negative_prompt.lower())

    def test_anime_routing_picks_anime_checkpoint(self):
        req = process_media_request(
            "Create an anime illustration of an elephant standing on a circus ball.",
            media_type="image",
            prompt_mode="Direct",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        self.assertEqual(req.applied_style.id, "anime")
        self.assertIsNotNone(req.selected_model)
        self.assertEqual(req.selected_model.style_family, "anime")
        self.assertIn("animagine", req.selected_model.model_id.lower())

    def test_incompatible_explicit_model_warns_user(self):
        req = process_media_request(
            "Create a photorealistic photograph of a woman sitting in a modern living room.",
            media_type="image",
            explicit_style="photorealistic",
            installed_models=SAMPLE_INSTALLED_IMAGES,
            explicit_model="animagineXLV31_v31.safetensors",
        )
        self.assertIn("does not reliably support", req.compatibility_warning)
        self.assertIn("Suggested compatible model", req.compatibility_warning)

    def test_prompt_modes_and_distinct_styles(self):
        self.assertEqual(len(IMAGE_STYLES), 14)
        self.assertEqual(len(VIDEO_STYLES), 8)

        direct = process_media_request(
            "A red apple on a wooden table",
            explicit_style="photorealistic",
            prompt_mode="Direct",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        enhanced = process_media_request(
            "A red apple on a wooden table",
            explicit_style="photorealistic",
            prompt_mode="Enhanced",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        creative = process_media_request(
            "A red apple on a wooden table",
            explicit_style="photorealistic",
            prompt_mode="Creative",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        self.assertEqual(direct.original_prompt, "A red apple on a wooden table")
        self.assertLess(len(direct.processed_prompt), len(enhanced.processed_prompt))
        self.assertIn("atmospheric background", creative.processed_prompt.lower())

        wc = process_media_request(
            "A red apple on a wooden table",
            explicit_style="watercolor",
            prompt_mode="Direct",
            installed_models=SAMPLE_INSTALLED_IMAGES,
        )
        self.assertNotEqual(direct.processed_prompt, wc.processed_prompt)
        self.assertEqual(map_image_style_to_video("photorealistic"), "Photorealistic Cinematic")
        self.assertEqual(map_image_style_to_video("watercolor"), "Watercolor Storybook")

    def test_classify_media_intent_respects_style(self):
        r1 = classify_media_intent("Realistic image of a woman")
        self.assertEqual(r1.intent, "image_gen")
        self.assertEqual(r1.style_preset, "photorealistic")

        r2 = classify_media_intent("Create an anime illustration of a cat")
        self.assertEqual(r2.intent, "image_gen")
        self.assertEqual(r2.style_preset, "anime")

    def test_generation_logger_sanitizes_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "test.db")
            logger = GenerationLogger(db_path=db)
            logger.log_generation(
                GenerationLogEntry(
                    log_id="g1",
                    job_id="j1",
                    session_id="s1",
                    original_prompt="test prompt",
                    processed_prompt="processed",
                    prompt_mode="Direct",
                    requested_style="photorealistic",
                    applied_style="photorealistic",
                    model="realvisxlV50_v50LightningBakedvae.safetensors",
                    seed=12345,
                    request_payload={"api_key": "secret123", "prompt": "processed"},
                )
            )
            logs = logger.list_logs(limit=5)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].request_payload["api_key"], "***REDACTED***")
            self.assertEqual(logs[0].seed, 12345)

    def test_conversation_persistence_and_titles(self):
        self.assertIn("Elephant", generate_conversation_title("Create a realistic image of an elephant"))
        self.assertIn("Image Generation", generate_conversation_title("Create a realistic image of an elephant"))
        self.assertIn("London Bridge Video", generate_conversation_title("Create a video about London Bridge"))

        with tempfile.TemporaryDirectory() as tmp:
            mem_db = os.path.join(tmp, "mem.db")
            job_db = os.path.join(tmp, "jobs.db")

            store = MemoryStore(db_path=mem_db)
            jobs = MediaJobStore(db_path=job_db)

            # Conv A: image generation
            sid_a = store.create_session("New Chat")
            store.add_message("user", "Create a realistic image of an elephant", session_id=sid_a)
            store.add_message("assistant", "Generating in background...", session_id=sid_a)
            job_a = jobs.create_job("image_gen", "Create a realistic image of an elephant", session_id=sid_a)

            # Conv B: separate chat
            sid_b = store.create_session("New Chat")
            store.add_message("user", "Help me debug my FastAPI backend", session_id=sid_b)

            # Reopen fresh store instances (simulating app restart)
            store2 = MemoryStore(db_path=mem_db)
            jobs2 = MediaJobStore(db_path=job_db)
            sessions = store2.list_sessions()
            ids = [s["id"] for s in sessions]
            self.assertIn(sid_a, ids)
            self.assertIn(sid_b, ids)

            # Rename Conv A and verify persistence
            store2.update_session_title(sid_a, "Elephant Photo Test")
            sessions_after = {s["id"]: s for s in store2.list_sessions()}
            self.assertEqual(sessions_after[sid_a]["title"], "Elephant Photo Test")

            # Background job belongs strictly to sid_a
            jobs_a = jobs2.list_jobs(session_id=sid_a)
            jobs_b = jobs2.list_jobs(session_id=sid_b)
            self.assertEqual(len(jobs_a), 1)
            self.assertEqual(jobs_a[0].job_id, job_a.job_id)
            self.assertEqual(len(jobs_b), 0)

    def test_scene_understanding_tests_a_through_e(self):
        # Test A: Subject and Action
        p_a = extract_scene_plan_deterministic("Create an image of a single elephant standing on top of a circus ball.")
        self.assertEqual(p_a.subject.entity, "elephant")
        self.assertEqual(p_a.subject.count, 1)
        self.assertEqual(p_a.spatial_relationships[0].relationship, "standing_on_top_of")
        self.assertEqual(p_a.objects[0].entity, "circus ball")
        self.assertEqual(p_a.composition, "single_coherent_scene")
        rendered_a = render_spatial_scene_prompt(p_a, "Create an image of a single elephant standing on top of a circus ball.")
        self.assertIn("one single elephant", rendered_a)
        self.assertIn("upper surface", rendered_a)
        self.assertIn("character sheet", build_composition_negatives(p_a))

        # Test B: Spatial Relationship
        p_b = extract_scene_plan_deterministic("Create a photograph of a golden retriever sitting inside a red wooden boat floating on a lake.")
        self.assertEqual(p_b.subject.entity, "golden retriever")
        self.assertEqual(p_b.spatial_relationships[0].relationship, "sitting_inside")
        self.assertIn("red wooden boat", p_b.objects[0].entity)

        # Test C: Subject Count
        p_c = extract_scene_plan_deterministic("Create an image of one red bicycle leaning against a brick wall.")
        self.assertEqual(p_c.subject.count, 1)
        self.assertIn("red bicycle", p_c.subject.entity)
        self.assertEqual(p_c.spatial_relationships[0].relationship, "leaning_against")

        # Test D: Multiple Subjects
        p_d = extract_scene_plan_deterministic("Create an image of three elephants walking across a grassland.")
        self.assertEqual(p_d.subject.count, 3)
        self.assertTrue(p_d.additional_subjects)
        self.assertEqual(p_d.spatial_relationships[0].relationship, "walking_across")

        # Test E: Composition
        p_e = extract_scene_plan_deterministic("Create a single cinematic scene of a lighthouse standing on a rocky coastline during a storm.")
        self.assertEqual(p_e.subject.count, 1)
        self.assertEqual(p_e.composition, "single_coherent_scene")

    def test_vlm_fidelity_validator_mocked(self):
        class _FakeLLM:
            def analyze_image(self, _path, _prompt):
                return (
                    '{"style_fidelity":"PASS","subject_fidelity":"PASS","count_fidelity":"PASS",'
                    '"action_fidelity":"FAIL","spatial_relationship_fidelity":"FAIL",'
                    '"composition_fidelity":"PASS","overall_prompt_fidelity":"FAIL",'
                    '"critical_failures":["Elephant is beside the ball instead of on top of it"],'
                    '"explanation":"Style matches but spatial relationship failed."}'
                )

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(b"fake")
            tmp_path = tf.name
        try:
            rep = validate_image_fidelity(tmp_path, "elephant on ball", "Photorealistic", llm_client=_FakeLLM())
            self.assertEqual(rep.style_fidelity, "PASS")
            self.assertEqual(rep.spatial_relationship_fidelity, "FAIL")
            self.assertEqual(rep.overall_prompt_fidelity, "FAIL")
            self.assertEqual(len(rep.critical_failures), 1)
        finally:
            os.unlink(tmp_path)


if __name__ == "__main__":
    unittest.main()
