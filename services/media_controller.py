"""Global Media Generation Controller & Conversational Intent Orchestrator."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import threading

from services.comfy_client import ComfyClient
from services.generation_logger import GenerationLogEntry, GenerationLogger
from services.image_generator import generate_image
from services.media_job_store import MediaJob, MediaJobStore
from services.model_registry import is_explicit_request, select_best_model
from services.prompt_builder import PromptBuilder, VisualBible
from services.prompt_fidelity import validate_image_fidelity
from services.prompt_intelligence import (
    ReferenceImageSpec,
    classify_visual_style,
    process_media_request,
)
from services.script_to_video import ScriptToVideoConfig, prepare_project_from_script
from services.style_system import get_style_preset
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
    "turn ", "convert ", "transform ", "reimagine", "restyle", "live action",
)

_REFINE_CUES = (
    "make the ", "change the ", "update the ", "use a ", "regenerate ",
    "redo ", "make it look", "longer", "shorter", "warmer", "darker",
    "more expressive", "background music", "scene ",
)

_REPEAT_IMAGE_CUES = (
    "do the same", "same thing", "same for this", "same style",
    "like the last", "like before", "apply the same", "now this",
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
    references: list | None = None


def classify_media_intent(
    text: str,
    active_project_id: str = "",
    last_image_path: str = "",
    has_image_attachment: bool = False,
    last_image_style: str = "",
    last_image_instruction: str = "",
) -> IntentResult:
    """Distinguish conversational questions from genuine media generation / refinement requests."""
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return IntentResult(intent="normal_chat")

    # Never trigger generation for informational questions about images/videos
    if any(low.startswith(q) for q in _QUESTION_PREFIXES):
        return IntentResult(intent="normal_chat")

    # Follow-up repeat cue with a newly attached image (e.g. "do the same for this now")
    if has_image_attachment and any(cue in low for cue in _REPEAT_IMAGE_CUES):
        eff_prompt = last_image_instruction or "transform this image into the same style"
        eff_style = last_image_style or "photorealistic"
        return IntentResult(
            intent="image_edit",
            prompt=eff_prompt,
            title=f"{raw[:44].strip()}",
            style_preset=eff_style,
        )

    # Check refinement of an active video project in conversation
    if active_project_id and any(cue in low for cue in _REFINE_CUES):
        if not ("new video" in low or "new project" in low or "image of" in low):
            return IntentResult(intent="video_refine", prompt=raw, title="Refining Active Video")

    # Check image edit / variation of last image
    if last_image_path and any(k in low for k in ("variation", "edit this image", "edit the image", "make the image")):
        return IntentResult(intent="image_edit", prompt=raw, title="Image Variation")

    has_create = any(v in low for v in _CREATE_VERBS)
    explicit_image_phrase = bool(
        re.match(
            r"^(?:a\s+)?(?:photorealistic|realistic|anime|cinematic|watercolor|oil\s+painting|3d)\s+"
            r"(?:image|picture|photo|photograph|portrait|illustration)\b",
            low,
        )
    )
    if not has_create and not explicit_image_phrase:
        if has_image_attachment:
            _detected_style, _style_src = classify_visual_style(raw, media_type="image")
            if _style_src == "prompt":
                return IntentResult(
                    intent="image_edit",
                    prompt=raw,
                    title=raw[:44].strip(),
                    style_preset=_detected_style,
                )
        return IntentResult(intent="normal_chat")

    mentions_video = any(
        w in low
        for w in ("video", "animation", "animated", "nursery rhyme", "short film", "movie", "clip", "story")
    )
    mentions_image = any(
        w in low
        for w in (
            "image",
            "picture",
            "photo",
            "portrait",
            "illustration",
            "artwork",
            "wallpaper",
            "sketch",
            "manga",
            "panel",
            "panels",
            "comic",
            "comics",
            "drawing",
        )
    )

    if not mentions_video and not mentions_image:
        if has_image_attachment and has_create:
            mentions_image = True
        elif len(raw.split()) <= 5 and any(w in low for w in ("something", "media", "art")):
            return IntentResult(
                intent="clarify",
                clarification="Would you like me to generate an **image** or a **video**, and what style/subject should I use?",
            )
        else:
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

    # Extract style preset using unified style classifier
    style, _src = classify_visual_style(
        raw,
        media_type="video" if mentions_video else "image",
    )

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
        intent="image_edit" if has_image_attachment else "image_gen",
        prompt=raw,
        title=raw[:44].strip(),
        style_preset=style,
        aspect_ratio=aspect,
    )


class MediaController:
    """Centralized orchestration layer between Luna Chat, Studio Workspaces, and ComfyUI/TTS/FFmpeg."""

    def __init__(
        self,
        job_store: MediaJobStore | None = None,
        studio_store: VideoStudioStore | None = None,
        gen_logger: GenerationLogger | None = None,
    ):
        self.job_store = job_store or MediaJobStore()
        self.studio_store = studio_store or VideoStudioStore()
        self.gen_logger = gen_logger or GenerationLogger()
        self.comfy = ComfyClient()

    def list_installed_image_models(self) -> list[tuple[str, str]]:
        ckpts = self.comfy.list_models("checkpoints")
        unets = [
            u for u in (self.comfy.list_models("diffusion_models") + self.comfy.list_models("unet"))
            if not any(v in u.lower() for v in ("wan", "ltx", "svd", "hunyuanvideo"))
        ]
        return [("sdxl", c) for c in ckpts] + [("flux", u) for u in unets]

    def list_installed_video_models(self) -> list[tuple[str, str]]:
        diffs = self.comfy.list_models("diffusion_models") + self.comfy.list_models("unet")
        ckpts = self.comfy.list_models("checkpoints")
        return [("wan", d) for d in diffs] + [("ltx", c) for c in ckpts]

    def available_image_model(self, style_id: str = "photorealistic", explicit_model: str = "") -> tuple[str, str]:
        installed = self.list_installed_image_models()
        if not installed:
            return "sdxl", ""
        style = get_style_preset(style_id, media_type="image")
        cap, _ = select_best_model(installed, style=style, explicit_model=explicit_model)
        if cap:
            return cap.pipeline, cap.model_id
        return installed[0]

    def available_video_model(self) -> tuple[str, str]:
        installed = self.list_installed_video_models()
        if installed:
            return installed[0]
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
        if intent_res.references:
            plan["references"] = list(intent_res.references)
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
        installed = self.list_installed_image_models()
        if not installed:
            return _emit(
                "FAILED",
                0,
                error="No local image checkpoint found in F:\\Luna Models\\ComfyUI\\models\\checkpoints.",
            )

        plan = dict(job.plan or {})
        refs = [
            ReferenceImageSpec.from_dict(r)
            for r in plan.get("references", [])
            if isinstance(r, dict) and r.get("path")
        ]
        effective_request = job.user_request
        target_style = plan.get("style_preset", "") or classify_visual_style(job.user_request, media_type="image")[0]
        is_explicit = is_explicit_request(job.user_request)
        has_kontext = any("kontext" in m[1].lower() for m in installed)
        # Skip cloud VLM description for explicit requests or when native Kontext editing is available
        if refs and os.path.exists(refs[0].path) and not is_explicit and not has_kontext:
            try:
                from services.llm_client import LLMClient
                vlm_prompt = (
                    "Describe ONLY the subject/character/creature/object in this image: "
                    "appearance, colors, clothing or armor, pose, expression, and key accessories/setting. "
                    "Do NOT mention the source medium (such as figurine, toy, statue, plastic, stand, "
                    "illustration, drawing, or photo frame). Plain descriptive text only, no JSON or markdown."
                )
                desc = LLMClient().analyze_image(refs[0].path, vlm_prompt)
                if desc and not desc.lstrip().startswith("{"):
                    cleaned_desc = desc.strip()
                    req_low = (job.user_request or "").lower()
                    noise_words = []
                    for w in ("figurine", "figure", "statue", "toy", "plastic", "pedestal", "stand", "cartoon", "anime", "manga", "illustration", "sketch"):
                        if w not in req_low:
                            noise_words.append(w)
                    if noise_words:
                        cleaned_desc = re.sub(
                            r"\b(" + "|".join(noise_words) + r")\b",
                            "",
                            cleaned_desc,
                            flags=re.IGNORECASE,
                        )
                        cleaned_desc = " ".join(cleaned_desc.split())
                    effective_request = f"{job.user_request}. {cleaned_desc}"
            except Exception:
                pass
        processed = process_media_request(
            effective_request,
            media_type="image",
            explicit_style=target_style,
            prompt_mode=plan.get("prompt_mode", "Direct"),
            creative_template_id=plan.get("creative_template", "none"),
            user_negative_prompt=plan.get("negative_prompt", ""),
            installed_models=installed,
            explicit_model=plan.get("model", ""),
            references=refs,
        )
        cap = processed.selected_model
        pipeline = cap.pipeline if cap else "sdxl"
        model_name = cap.model_id if cap else installed[0][1]

        aspect = plan.get("aspect_ratio", "16:9")
        w, h = (768, 1344) if aspect == "9:16" else ((1024, 1024) if aspect == "1:1" else (1344, 768))
        ref_image_path = refs[0].path if refs and os.path.exists(refs[0].path) else ""
        req_low = (job.user_request or "").lower()
        user_forced_aspect = any(
            tok in req_low for tok in ("16:9", "9:16", "1:1", "4:3", "3:4", "landscape", "portrait", "vertical", "square", "widescreen")
        )
        if ref_image_path and not user_forced_aspect:
            # Match reference image aspect ratio so subjects aren't cropped or disfigured during img2img
            try:
                from PIL import Image
                with Image.open(ref_image_path) as im:
                    rw, rh = im.size
                if rw > 0 and rh > 0:
                    scale = 1024.0 / max(rw, rh)
                    w = max(512, int(round((rw * scale) / 64.0) * 64))
                    h = max(512, int(round((rh * scale) / 64.0) * 64))
            except Exception:
                pass
        default_denoise = 0.74 if (ref_image_path and is_explicit) else (0.58 if ref_image_path else 1.0)
        denoise = float(plan.get("denoise", default_denoise))
        steps = int(plan.get("steps") or (cap.default_steps if cap else 25))
        cfg = float(plan.get("cfg") or (cap.default_cfg if cap else 6.5))
        sampler_name = plan.get("sampler") or (cap.default_sampler if cap else "dpmpp_2m")
        scheduler = plan.get("scheduler") or (cap.default_scheduler if cap else "karras")
        seed = int(plan.get("seed", -1))

        plan.update({
            "processed_prompt": processed.processed_prompt,
            "applied_style": processed.applied_style.id,
            "applied_style_name": processed.applied_style.name,
            "model": model_name,
            "pipeline": pipeline,
            "steps": steps,
            "cfg": cfg,
            "sampler": sampler_name,
            "scheduler": scheduler,
            "denoise": denoise,
            "compatibility_warning": processed.compatibility_warning,
            "scene_plan": processed.scene_plan.to_dict() if processed.scene_plan else {},
        })
        _emit("GENERATING_REFERENCE_IMAGES", 10, plan=plan)

        def _on_img_progress(step: int, total: int):
            if total > 0:
                pct = 12 + int(83 * (step / total))
                _emit("RENDERING", max(12, min(95, pct)), plan=plan)

        with _GPU_SEMAPHORE:
            res = generate_image(
                prompt=processed.processed_prompt,
                model_name=model_name,
                pipeline_type=pipeline,
                negative_prompt=processed.negative_prompt,
                width=w,
                height=h,
                steps=steps,
                cfg=cfg,
                seed=seed,
                sampler_name=sampler_name,
                scheduler=scheduler,
                reference_image_path=ref_image_path,
                denoise=denoise,
                on_status=lambda _m: None,
                on_progress=_on_img_progress,
                cancel_check=cancel_check,
                job_id=job.job_id,
            )

        plan["seed"] = res.seed
        fidelity_dict = {}
        fidelity_failed = False
        fidelity_err = ""
        # Skip cloud Gemini fidelity validation for explicit/uncensored or reference-edit local generations
        should_validate = bool(plan.get("validate_fidelity", True)) and not is_explicit and not ref_image_path
        if res.success and res.file_path and should_validate:
            report = validate_image_fidelity(
                res.file_path,
                original_prompt=processed.original_prompt,
                applied_style_name=processed.applied_style.name,
                scene_plan=processed.scene_plan,
            )
            fidelity_dict = report.to_dict()
            plan["fidelity_report"] = fidelity_dict
            if report.overall_prompt_fidelity == "FAIL":
                fidelity_failed = True
                fails = ", ".join(report.critical_failures or []) or "subject mismatch"
                expl = f" {report.explanation}" if report.explanation else ""
                fidelity_err = f"Prompt fidelity warning: {fails}.{expl}".strip()

        self.gen_logger.log_generation(
            GenerationLogEntry(
                log_id="",
                job_id=job.job_id,
                session_id=job.session_id,
                media_type="image",
                original_prompt=processed.original_prompt,
                processed_prompt=processed.processed_prompt,
                prompt_mode=processed.prompt_mode,
                requested_style=processed.requested_style_id,
                applied_style=processed.applied_style.id,
                creative_template=processed.creative_template_id,
                provider="comfyui",
                model=model_name,
                pipeline=pipeline,
                negative_prompt=processed.negative_prompt,
                seed=res.seed,
                parameters={
                    "width": w,
                    "height": h,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler": sampler_name,
                    "scheduler": scheduler,
                    "scene_plan": plan.get("scene_plan", {}),
                    "fidelity_report": fidelity_dict,
                },
                references=[r.to_dict() for r in refs],
                request_payload={
                    "pipeline": pipeline,
                    "checkpoint": model_name,
                    "prompt": processed.processed_prompt,
                    "negative_prompt": processed.negative_prompt,
                    "width": w,
                    "height": h,
                    "steps": steps,
                    "cfg": cfg,
                    "seed": res.seed,
                    "sampler": sampler_name,
                    "scheduler": scheduler,
                },
                output_paths=res.file_paths or ([res.file_path] if res.file_path else []),
                status="failed" if (not res.success or fidelity_failed) else "completed",
                error=fidelity_err or res.error,
            )
        )

        if not res.success:
            stage = "CANCELLED" if (cancel_check and cancel_check()) else "FAILED"
            return _emit(stage, 0, plan=plan, error=res.error, cancelled=(stage == "CANCELLED"))

        if fidelity_failed:
            return _emit(
                "FAILED",
                0,
                plan=plan,
                output_files=[],
                thumbnail_path="",
                error=fidelity_err,
            )

        return _emit(
            "COMPLETED",
            100,
            plan=plan,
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
