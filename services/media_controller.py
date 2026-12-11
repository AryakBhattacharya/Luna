"""Global Media Generation Controller & Conversational Intent Orchestrator."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import threading

from services.comfy_client import ComfyClient
from services.image_generator import generate_image
from services.media_job_store import MediaJob, MediaJobStore
from services.prompt_builder import DEFAULT_HISTORICAL_NEGATIVE, PromptBuilder, VisualBible
from services.script_to_video import ScriptToVideoConfig, prepare_project_from_script
from services.timeline_engine import apply_timeline_plan
from services.video_assembler import RenderConfig, assemble_project
from services.video_generator import generate_video
from services.video_studio_store import VideoStudioStore
from services.voiceover_service import VoiceoverService

# Enforce 1 concurrent GPU generation job on 8 GB VRAM hardware
_GPU_SEMAPHORE = threading.Semaphore(1)

_QUESTION_PREFIXES = (
    "how ", "what ", "why ", "when ", "where ", "who ", "which ",
    "explain ", "describe ", "can you explain", "tell me about", "is it possible",
)

_CREATE_VERBS = (
    "generate", "create", "make", "produce", "render", "draw", "paint",
    "animate", "build", "design", "illustrate", "show me an image", "show me a video",
)

_REFINE_CUES = (
    "make the ", "change the ", "update the ", "use a ", "regenerate ",
    "redo ", "make it look", "longer", "shorter", "warmer", "darker",
    "more expressive", "background music", "scene ",
)


@dataclass
class IntentResult:
    intent: str  # normal_chat | image_gen | image_edit | video_gen | video_refine | clarify
    prompt: str = ""
    title: str = ""
    duration_sec: float = 30.0
    style_preset: str = "Cinematic 3D Animation"
    aspect_ratio: str = "16:9"
    clarification: str = ""


def classify_media_intent(
    text: str,
    active_project_id: str = "",
    last_image_path: str = "",
) -> IntentResult:
    """Distinguish conversational questions from genuine media generation / refinement requests."""
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return IntentResult(intent="normal_chat")

    # Never trigger generation for informational questions about images/videos
    if any(low.startswith(q) for q in _QUESTION_PREFIXES):
        return IntentResult(intent="normal_chat")

    # Check refinement of an active video project in conversation
    if active_project_id and any(cue in low for cue in _REFINE_CUES):
        if not ("new video" in low or "new project" in low or "image of" in low):
            return IntentResult(intent="video_refine", prompt=raw, title="Refining Active Video")

    # Check image edit / variation of last image
    if last_image_path and any(k in low for k in ("variation", "edit this image", "edit the image", "make the image")):
        return IntentResult(intent="image_edit", prompt=raw, title="Image Variation")

    has_create = any(v in low for v in _CREATE_VERBS)
    if not has_create:
        return IntentResult(intent="normal_chat")

    mentions_video = any(
        w in low
        for w in ("video", "animation", "animated", "nursery rhyme", "short film", "movie", "clip", "story")
    )
    mentions_image = any(
        w in low
        for w in ("image", "picture", "photo", "portrait", "illustration", "artwork", "wallpaper", "sketch")
    )

    if not mentions_video and not mentions_image:
        if len(raw.split()) <= 5 and any(w in low for w in ("something", "media", "art")):
            return IntentResult(
                intent="clarify",
                clarification="Would you like me to generate an **image** or a **video**, and what style/subject should I use?",
            )
        return IntentResult(intent="normal_chat")

    # Extract duration if mentioned (e.g. "30 seconds", "45s")
    dur = 30.0
    m_dur = re.search(r"(\d+)\s*(?:second|sec|s\b)", low)
    if m_dur:
        dur = max(5.0, min(180.0, float(m_dur.group(1))))

    # Extract aspect ratio
    aspect = "16:9"
    if any(k in low for k in ("9:16", "vertical", "portrait", "shorts", "reels", "tiktok")):
        aspect = "9:16"
    elif any(k in low for k in ("1:1", "square")):
        aspect = "1:1"

    # Extract style preset
    style = "Cinematic 3D Animation"
    if "watercolor" in low:
        style = "Watercolor Storybook"
    elif "storybook" in low:
        style = "Animated Storybook"
    elif "dark fantasy" in low:
        style = "Dark Fantasy Animation"
    elif "photorealistic" in low or "realistic" in low:
        style = "Photorealistic Cinematic"
    elif "documentary" in low:
        style = "Documentary"

    if mentions_video:
        return IntentResult(
            intent="video_gen",
            prompt=raw,
            title=raw[:44].strip(),
            duration_sec=dur,
            style_preset=style,
            aspect_ratio=aspect,
        )

    return IntentResult(
        intent="image_gen",
        prompt=raw,
        title=raw[:44].strip(),
        style_preset=style,
        aspect_ratio=aspect,
    )


class MediaController:
    """Centralized orchestration layer between Luna Chat, Studio Workspaces, and ComfyUI/TTS/FFmpeg."""

    def __init__(self, job_store: MediaJobStore | None = None, studio_store: VideoStudioStore | None = None):
        self.job_store = job_store or MediaJobStore()
        self.studio_store = studio_store or VideoStudioStore()
        self.comfy = ComfyClient()

    def available_image_model(self) -> tuple[str, str]:
        ckpts = self.comfy.list_models("checkpoints")
        if ckpts:
            return "sdxl", ckpts[0]
        unets = self.comfy.list_models("diffusion_models") + self.comfy.list_models("unet")
        if unets:
            return "flux", unets[0]
        return "sdxl", ""

    def available_video_model(self) -> tuple[str, str]:
        diffs = self.comfy.list_models("diffusion_models") + self.comfy.list_models("unet")
        if diffs:
            return "wan", diffs[0]
        ckpts = self.comfy.list_models("checkpoints")
        if ckpts:
            return "ltx", ckpts[0]
        return "wan", ""

    def create_chat_job(
        self,
        intent_res: IntentResult,
        session_id: str = "",
        active_project_id: str = "",
    ) -> MediaJob:
        plan = {
            "prompt": intent_res.prompt,
            "duration_sec": intent_res.duration_sec,
            "style_preset": intent_res.style_preset,
            "aspect_ratio": intent_res.aspect_ratio,
        }
        return self.job_store.create_job(
            job_type=intent_res.intent,
            user_request=intent_res.prompt,
            title=intent_res.title or intent_res.prompt[:44],
            session_id=session_id,
            project_id=active_project_id if intent_res.intent == "video_refine" else "",
            plan=plan,
        )

    def execute_job(self, job_id: str, on_job_update=None, cancel_check=None) -> MediaJob:
        job = self.job_store.get_job(job_id)
        if not job:
            raise ValueError(f"Job {job_id} not found")

        def _emit(stage: str, pct: int, **extra):
            updated = self.job_store.update_job(job_id, stage=stage, progress_pct=pct, **extra)
            if on_job_update and updated:
                on_job_update(updated)
            return updated

        try:
            if job.job_type in ("image_gen", "image_edit"):
                return self._run_image_job(job, _emit, cancel_check)
            if job.job_type == "video_refine":
                return self._run_video_refine_job(job, _emit, cancel_check)
            return self._run_video_job(job, _emit, cancel_check)
        except Exception as exc:
            err_msg = str(exc)
            stage = "CANCELLED" if "cancel" in err_msg.lower() else "FAILED"
            return _emit(stage, job.progress_pct, error=err_msg, cancelled=(stage == "CANCELLED"))

    def _run_image_job(self, job: MediaJob, _emit, cancel_check) -> MediaJob:
        pipeline, model_name = self.available_image_model()
        if not model_name:
            return _emit(
                "FAILED",
                0,
                error="No local image checkpoint found in F:\\Luna Models\\ComfyUI\\models\\checkpoints.",
            )

        _emit("GENERATING_REFERENCE_IMAGES", 10)
        plan = job.plan or {}
        aspect = plan.get("aspect_ratio", "16:9")
        w, h = (768, 1344) if aspect == "9:16" else ((1024, 1024) if aspect == "1:1" else (1344, 768))

        with _GPU_SEMAPHORE:
            res = generate_image(
                prompt=job.user_request,
                model_name=model_name,
                pipeline_type=pipeline,
                negative_prompt=DEFAULT_HISTORICAL_NEGATIVE if pipeline == "sdxl" else "",
                width=w,
                height=h,
                on_status=lambda _m: None,
                cancel_check=cancel_check,
            )

        if not res.success:
            stage = "CANCELLED" if (cancel_check and cancel_check()) else "FAILED"
            return _emit(stage, 0, error=res.error, cancelled=(stage == "CANCELLED"))

        return _emit(
            "COMPLETED",
            100,
            output_files=res.file_paths or [res.file_path],
            thumbnail_path=res.file_path,
        )

    def _run_video_job(self, job: MediaJob, _emit, cancel_check) -> MediaJob:
        pipeline, model_name = self.available_video_model()
        if not model_name:
            return _emit(
                "FAILED",
                0,
                error="No local video model found in F:\\Luna Models\\ComfyUI\\models\\diffusion_models.",
            )

        plan = job.plan or {}
        _emit("PLANNING", 5)

        project = self.studio_store.get_project(job.project_id) if job.project_id else None
        if project:
            scenes = self.studio_store.list_scenes(project.id)
        else:
            cfg = ScriptToVideoConfig(
                project_name=job.title or "Luna Story",
                script_text=job.user_request,
                target_duration=float(plan.get("duration_sec", 30.0)),
                aspect_ratio=plan.get("aspect_ratio", "16:9"),
                visual_style_preset=plan.get("style_preset", "Cinematic 3D Animation"),
                pipeline_type=pipeline,
                model_name=model_name,
                use_llm_breakdown=True,
                prepare_only=True,
            )
            project, scenes = prepare_project_from_script(self.studio_store, cfg)
            _emit("PLANNING", 10, project_id=project.id, total_scenes=len(scenes))

        return self._execute_project_pipeline(project, scenes, _emit, cancel_check)

    def _run_video_refine_job(self, job: MediaJob, _emit, cancel_check) -> MediaJob:
        project = self.studio_store.get_project(job.project_id)
        if not project:
            return _emit("FAILED", 0, error="No active video project found to refine.")

        low = job.user_request.lower()
        scenes = self.studio_store.list_scenes(project.id)
        _emit("PLANNING", 10, total_scenes=len(scenes))

        # Apply targeted natural-language updates without wiping completed work
        if "3d" in low or "storybook" in low or "nursery rhyme" in low:
            self.studio_store.update_project(project.id, visual_style_preset="Cinematic 3D Animation")
        if "warmer" in low or "warm color" in low:
            vb = VisualBible.from_dict(project.visual_bible)
            vb.color_palette = "warm golden amber palette, soft torchlight"
            self.studio_store.update_project(project.id, visual_bible=vb.to_dict())
        if "expressive" in low:
            vb = VisualBible.from_dict(project.visual_bible)
            vb.animation_style = "expressive facial animation, lively character gestures"
            self.studio_store.update_project(project.id, visual_bible=vb.to_dict())

        # Check if a specific scene number was mentioned (e.g. "second scene", "scene 3", "third scene")
        ordinal_map = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
        target_num = None
        m_num = re.search(r"scene\s*(\d+)", low)
        if m_num:
            target_num = int(m_num.group(1))
        else:
            for word, num in ordinal_map.items():
                if word in low:
                    target_num = num
                    break

        if target_num is not None:
            for s in scenes:
                if s.scene_number == target_num and not s.locked:
                    if "longer" in low:
                        new_dur = round(s.duration + 1.5, 2)
                        self.studio_store.update_scene(s.id, duration=new_dur, frame_count=min(129, int(new_dur * s.fps)), status="pending")
                    elif "shorter" in low:
                        new_dur = max(1.5, round(s.duration - 1.0, 2))
                        self.studio_store.update_scene(s.id, duration=new_dur, frame_count=max(17, int(new_dur * s.fps)), status="pending")
                    else:
                        self.studio_store.update_scene(s.id, status="pending")

        project = self.studio_store.get_project(project.id)
        scenes = self.studio_store.list_scenes(project.id)
        return self._execute_project_pipeline(project, scenes, _emit, cancel_check)

    def _execute_project_pipeline(self, project, scenes, _emit, cancel_check) -> MediaJob:
        total = len(scenes)
        if total == 0:
            return _emit("FAILED", 0, error="Project has 0 scenes.")

        pipeline, default_model = self.available_video_model()
        completed_clips = sum(
            1 for s in scenes if s.status == "completed" and s.generated_video_path and os.path.exists(s.generated_video_path)
        )
        _emit("GENERATING_SCENES", 15, project_id=project.id, completed_scenes=completed_clips, total_scenes=total)

        # 1. Generate only missing/pending/failed scenes sequentially
        with _GPU_SEMAPHORE:
            pending = [
                s for s in scenes
                if not s.locked and (s.status != "completed" or not s.generated_video_path or not os.path.exists(s.generated_video_path))
            ]
            for idx, scene in enumerate(pending, start=1):
                if cancel_check and cancel_check():
                    return _emit("CANCELLED", 15 + int((completed_clips / total) * 50), cancelled=True, error="Cancelled.")

                sdir = self.studio_store.scene_dir(project, scene.scene_number)
                full_prompt = PromptBuilder.build_scene_prompt(project, scene)
                neg_prompt = PromptBuilder.build_negative_prompt(project, scene)
                ref_img = PromptBuilder.resolve_reference_image(project, scene)
                self.studio_store.update_scene(scene.id, status="processing")

                vres = generate_video(
                    prompt=full_prompt,
                    model_name=scene.model_name or project.default_model or default_model,
                    pipeline_type=scene.pipeline_type or project.default_pipeline or pipeline,
                    negative_prompt=neg_prompt,
                    start_image_path=ref_img,
                    width=scene.width,
                    height=scene.height,
                    length=scene.frame_count,
                    fps=scene.fps,
                    output_dir=str(sdir),
                    unload_ollama=(idx == 1),
                    free_comfy_after=(idx == len(pending)),
                    upscale_720p=True,
                    cancel_check=cancel_check,
                )
                if not vres.success:
                    self.studio_store.update_scene(scene.id, status="failed")
                    return _emit(
                        "FAILED",
                        15 + int((completed_clips / total) * 50),
                        completed_scenes=completed_clips,
                        error=f"Scene {scene.scene_number} failed: {vres.error}",
                    )

                target_mp4 = sdir / "generated.mp4"
                if str(vres.file_path) != str(target_mp4):
                    shutil.copy2(vres.file_path, target_mp4)
                self.studio_store.update_scene(scene.id, generated_video_path=str(target_mp4), status="completed")
                completed_clips += 1
                _emit(
                    "GENERATING_SCENES",
                    15 + int((completed_clips / total) * 50),
                    completed_scenes=completed_clips,
                )

        # 2. Generate missing voiceovers on CPU
        scenes = self.studio_store.list_scenes(project.id)
        _emit("GENERATING_VOICEOVER", 70)
        vo_svc = VoiceoverService()
        try:
            for scene in scenes:
                if cancel_check and cancel_check():
                    return _emit("CANCELLED", 70, cancelled=True, error="Cancelled.")
                if not scene.narration_enabled or not (scene.voiceover_text or "").strip():
                    continue
                if scene.narration_audio_path and os.path.exists(scene.narration_audio_path):
                    continue
                out_wav = str(self.studio_store.scene_dir(project, scene.scene_number) / "narration.wav")
                ares = vo_svc.synthesize(text=scene.voiceover_text, out_wav=out_wav, engine="kokoro")
                if ares.success:
                    self.studio_store.update_scene(
                        scene.id,
                        narration_audio_path=ares.file_path,
                        narration_duration=ares.duration,
                        narration_engine="kokoro",
                    )
        finally:
            vo_svc.unload_all()

        # 3. Assemble & Render via FFmpeg
        _emit("RENDERING", 85)
        scenes = self.studio_store.list_scenes(project.id)
        out_w, out_h = (720, 1280) if project.aspect_ratio == "9:16" else ((1080, 1080) if project.aspect_ratio == "1:1" else (1280, 720))
        rres = assemble_project(
            project,
            scenes,
            RenderConfig(
                width=out_w,
                height=out_h,
                fps=24,
                transition=project.transition_type or "crossfade",
                transition_duration=float(project.transition_duration or 0.5),
                burn_subtitles=True,
            ),
            cancel_check=cancel_check,
        )
        if not rres.success:
            return _emit("FAILED", 85, error=rres.error)

        self.studio_store.update_project(project.id, final_video_path=rres.output_path)
        return _emit(
            "COMPLETED",
            100,
            completed_scenes=total,
            output_files=[rres.output_path],
        )
