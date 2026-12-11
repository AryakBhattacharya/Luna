"""One-click Script-to-Video automation pipeline for Luna Video Studio."""

from dataclasses import dataclass
import json
import os
import re
import shutil

from services.comfy_client import ComfyClient
from services.prompt_builder import DEFAULT_HISTORICAL_NEGATIVE, PromptBuilder
from services.timeline_engine import apply_timeline_plan
from services.video_assembler import RenderConfig, assemble_project
from services.video_generator import generate_video
from services.video_studio_store import ASPECT_TO_RESOLUTION, VideoProject, VideoStudioStore
from services.voiceover_service import VoiceoverService, estimate_narration_duration


@dataclass
class ScriptToVideoConfig:
    project_name: str
    script_text: str
    target_duration: float = 30.0
    aspect_ratio: str = "16:9"
    visual_style_preset: str = "Cinematic 3D Animation"
    visual_style: str = ""
    global_negative_prompt: str = DEFAULT_HISTORICAL_NEGATIVE
    default_reference_image: str = ""
    pipeline_type: str = "wan"
    model_name: str = ""
    tts_engine: str = "kokoro"
    voice_id: str = "af_heart"
    sample_path: str = ""
    bgm_path: str = ""
    bgm_volume: float = 0.25
    transition: str = "crossfade"
    burn_subtitles: bool = True
    upscale_720p: bool = True
    use_llm_breakdown: bool = False
    prepare_only: bool = False


@dataclass
class ScriptToVideoResult:
    success: bool
    project_id: str = ""
    output_path: str = ""
    scene_count: int = 0
    error: str = ""


def _snap_frames(duration_sec: float, fps: int = 16) -> int:
    raw = max(17, int(round(duration_sec * fps)))
    return ((raw - 1) // 4) * 4 + 1


def split_script_deterministic(script_text: str, fps: int = 16) -> list[dict]:
    """Split a script into timed scenes without requiring an LLM."""
    lines = [ln.strip() for ln in (script_text or "").splitlines() if ln.strip()]
    if len(lines) <= 1 and script_text.strip():
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", script_text.strip()) if s.strip()]
        lines = sentences or [script_text.strip()]

    scenes = []
    for idx, line in enumerate(lines, start=1):
        est_dur = max(2.5, estimate_narration_duration(line, speed=0.95) + 0.3)
        frames = min(129, _snap_frames(est_dur, fps=fps))
        scenes.append({
            "title": f"Scene {idx}",
            "prompt": line,
            "voiceover_text": line,
            "frame_count": frames,
            "duration": round(est_dur, 2),
            "camera_movement": "Slow Push-In" if idx % 2 == 1 else "Wide Establishing Pan",
        })
    return scenes


def break_script_with_llm(script_text: str, visual_style: str = "", fps: int = 16) -> tuple[list[dict], dict]:
    """Use Luna's local LLM to turn a script into structured scenes + Visual Bible."""
    try:
        from services.llm_client import LLMClient

        client = LLMClient()
        sys_prompt = (
            "You are an animated film director. Break the script into 4 to 8 chronological scenes and a Visual Bible. "
            "Return ONLY JSON with keys: "
            '"visual_bible": {"art_direction": "...", "historical_period": "...", "environment_desc": "...", '
            '"color_palette": "...", "lighting_style": "...", "characters": [{"name": "...", "appearance": "...", "costume": "..."}]}, '
            '"scenes": [{"title": "...", "prompt": "detailed visual shot", "voiceover_text": "...", "camera_movement": "Slow Push-In", "duration_sec": 3.5}].'
        )
        user_msg = f"Visual style: {visual_style}\n\nScript:\n{script_text}"
        msg = client.call_model(
            "magnitude",
            client.default_model,
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_msg}],
        )
        raw = getattr(msg, "content", "") or ""
        match = re.search(r"\{[\s\S]*\}", raw)
        if not match:
            return split_script_deterministic(script_text, fps=fps), {}
        parsed = json.loads(match.group(0))
        scene_list = parsed.get("scenes", [])
        if not isinstance(scene_list, list) or not scene_list:
            return split_script_deterministic(script_text, fps=fps), {}

        out = []
        for idx, item in enumerate(scene_list, start=1):
            vo = str(item.get("voiceover_text") or "").strip()
            pr = str(item.get("prompt") or vo).strip()
            dur = float(item.get("duration_sec") or max(2.5, estimate_narration_duration(vo) + 0.3))
            out.append({
                "title": str(item.get("title") or f"Scene {idx}"),
                "prompt": pr,
                "voiceover_text": vo,
                "camera_movement": str(item.get("camera_movement") or "Auto / Smooth Cinematic"),
                "frame_count": min(129, _snap_frames(dur, fps=fps)),
                "duration": round(dur, 2),
            })
        vb = parsed.get("visual_bible", {})
        return out, (vb if isinstance(vb, dict) else {})
    except Exception:
        return split_script_deterministic(script_text, fps=fps), {}


def prepare_project_from_script(
    store: VideoStudioStore,
    config: ScriptToVideoConfig,
    on_status=None,
) -> tuple[VideoProject, list]:
    """Create a project, Visual Bible, and balanced timeline from a script without running heavy GPU jobs."""
    if on_status:
        on_status("Organizing script into scenes and Visual Bible...")

    fps = 16
    if config.use_llm_breakdown:
        scene_specs, vb_dict = break_script_with_llm(config.script_text, config.visual_style_preset, fps=fps)
        ComfyClient().unload_ollama_vram()
    else:
        scene_specs = split_script_deterministic(config.script_text, fps=fps)
        vb_dict = {}

    if config.default_reference_image:
        vb_dict["default_reference_image"] = config.default_reference_image

    project = store.create_project(
        name=config.project_name.strip() or "Auto Video",
        aspect_ratio=config.aspect_ratio,
        target_duration=float(config.target_duration or 30.0),
        fps=fps,
        visual_style=config.visual_style,
        visual_style_preset=config.visual_style_preset,
        visual_bible=vb_dict,
        global_negative_prompt=config.global_negative_prompt,
        default_pipeline=config.pipeline_type,
        default_model=config.model_name,
        timeline_mode="automatic",
    )

    if config.bgm_path and os.path.exists(config.bgm_path):
        store.update_project(
            project.id,
            audio_config={
                "bgm_path": config.bgm_path,
                "bgm_volume": config.bgm_volume,
                "narration_volume": 1.0,
                "sfx_volume": 0.8,
                "ambient_volume": 0.5,
                "bgm_fade_in": 1.5,
                "bgm_fade_out": 2.0,
                "bgm_loop": True,
                "ducking_enabled": True,
            },
        )
        project = store.get_project(project.id)

    res_label, w, h = ASPECT_TO_RESOLUTION.get(config.aspect_ratio, ASPECT_TO_RESOLUTION["16:9"])
    for spec in scene_specs:
        store.add_scene(
            project.id,
            title=spec["title"],
            prompt=spec["prompt"],
            voiceover_text=spec["voiceover_text"],
            camera_movement=spec.get("camera_movement", "Auto / Smooth Cinematic"),
            pipeline_type=config.pipeline_type,
            model_name=config.model_name,
            resolution=res_label,
            width=w,
            height=h,
            frame_count=spec["frame_count"],
            duration=spec.get("duration", 3.0),
            fps=fps,
        )

    scenes = store.list_scenes(project.id)
    apply_timeline_plan(store, project, scenes)
    return store.get_project(project.id), store.list_scenes(project.id)


def run_script_to_video(
    store: VideoStudioStore,
    config: ScriptToVideoConfig,
    on_status=None,
    on_progress=None,
    cancel_check=None,
) -> ScriptToVideoResult:
    if not (config.script_text or "").strip():
        return ScriptToVideoResult(success=False, error="Script text is empty.")

    if on_progress:
        on_progress(5)
    project, scenes = prepare_project_from_script(store, config, on_status=on_status)

    if config.prepare_only:
        if on_progress:
            on_progress(100)
        return ScriptToVideoResult(success=True, project_id=project.id, scene_count=len(scenes))

    n = len(scenes)
    # 1. Generate video clips sequentially (10% -> 65%)
    for idx, scene in enumerate(scenes, start=1):
        if cancel_check and cancel_check():
            return ScriptToVideoResult(success=False, project_id=project.id, error="Cancelled.")
        if on_status:
            on_status(f"Generating video clip {idx}/{n} ({scene.title})...")
        sdir = store.scene_dir(project, scene.scene_number)
        full_prompt = PromptBuilder.build_scene_prompt(project, scene)
        neg_prompt = PromptBuilder.build_negative_prompt(project, scene)
        ref_img = PromptBuilder.resolve_reference_image(project, scene)

        vres = generate_video(
            prompt=full_prompt,
            model_name=config.model_name,
            pipeline_type=config.pipeline_type,
            negative_prompt=neg_prompt,
            start_image_path=ref_img,
            width=scene.width,
            height=scene.height,
            length=scene.frame_count,
            fps=scene.fps,
            output_dir=str(sdir),
            unload_ollama=(idx == 1),
            free_comfy_after=(idx == n),
            upscale_720p=config.upscale_720p,
            on_status=on_status,
            cancel_check=cancel_check,
        )
        if not vres.success:
            store.update_scene(scene.id, status="failed")
            return ScriptToVideoResult(
                success=False,
                project_id=project.id,
                scene_count=n,
                error=f"Scene {idx} failed: {vres.error}",
            )
        target_mp4 = sdir / "generated.mp4"
        if str(vres.file_path) != str(target_mp4):
            shutil.copy2(vres.file_path, target_mp4)
        store.update_scene(scene.id, generated_video_path=str(target_mp4), status="completed")
        if on_progress:
            on_progress(10 + int((idx / n) * 55))

    # 2. Synthesize narration on CPU (65% -> 85%)
    vo_svc = VoiceoverService()
    try:
        for idx, scene in enumerate(scenes, start=1):
            if cancel_check and cancel_check():
                return ScriptToVideoResult(success=False, project_id=project.id, error="Cancelled.")
            if not scene.voiceover_text.strip():
                continue
            if on_status:
                on_status(f"Synthesizing narration {idx}/{n}...")
            out_wav = str(store.scene_dir(project, scene.scene_number) / "narration.wav")
            ares = vo_svc.synthesize(
                text=scene.voiceover_text,
                out_wav=out_wav,
                engine=config.tts_engine,
                voice_id=config.voice_id,
                sample_path=config.sample_path,
                on_status=on_status,
            )
            if ares.success:
                store.update_scene(
                    scene.id,
                    narration_audio_path=ares.file_path,
                    narration_duration=ares.duration,
                    narration_engine=config.tts_engine,
                )
            if on_progress:
                on_progress(65 + int((idx / n) * 20))
    finally:
        vo_svc.unload_all()

    # 3. Assemble final video via FFmpeg (85% -> 100%)
    if on_status:
        on_status("Assembling final video with FFmpeg...")
    out_w, out_h = (720, 1280) if config.aspect_ratio == "9:16" else ((1080, 1080) if config.aspect_ratio == "1:1" else (1280, 720))
    final_scenes = store.list_scenes(project.id)
    rres = assemble_project(
        project,
        final_scenes,
        RenderConfig(
            width=out_w,
            height=out_h,
            fps=24,
            transition=config.transition,
            burn_subtitles=config.burn_subtitles,
        ),
        on_status=on_status,
        cancel_check=cancel_check,
    )
    if not rres.success:
        return ScriptToVideoResult(success=False, project_id=project.id, scene_count=n, error=rres.error)

    store.update_project(project.id, final_video_path=rres.output_path)
    if on_progress:
        on_progress(100)
    return ScriptToVideoResult(
        success=True,
        project_id=project.id,
        output_path=rres.output_path,
        scene_count=n,
    )
