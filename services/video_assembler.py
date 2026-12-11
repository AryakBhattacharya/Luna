"""Automated FFmpeg video assembly and export service for Luna Video Studio."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import tempfile
import time

from services.video_studio_store import VideoProject, VideoScene, VideoStudioStore

EXPORT_RESOLUTIONS = {
    "720p Landscape (1280×720)": (1280, 720),
    "1080p Landscape (1920×1080)": (1920, 1080),
    "720p Portrait (720×1280)": (720, 1280),
    "1080p Portrait (1080×1920)": (1080, 1920),
    "Square (1080×1080)": (1080, 1080),
    "Custom": (0, 0),
}

TRANSITION_TYPES = {
    "Hard Cut": "none",
    "Crossfade": "crossfade",
    "Dissolve": "dissolve",
    "Fade to Black": "fadeblack",
    "Fade to White": "fadewhite",
}


@dataclass
class RenderConfig:
    width: int = 1280
    height: int = 720
    fps: int = 24
    codec: str = "libx264"
    audio_bitrate: str = "192k"
    transition: str = "crossfade"  # "none" | "crossfade" | "dissolve" | "fadeblack" | "fadewhite"
    transition_duration: float = 0.5
    burn_subtitles: bool = False
    include_audio: bool = True
    audio_only: bool = False
    output_path: str = ""


@dataclass
class RenderResult:
    success: bool
    output_path: str = ""
    duration: float = 0.0
    error: str = ""


def probe_duration(media_path: str) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                media_path,
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return max(0.0, float(out))
    except Exception:
        return 0.0


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hrs = ms_total // 3600000
    mins = (ms_total % 3600000) // 60000
    secs = (ms_total % 60000) // 1000
    ms = ms_total % 1000
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def write_srt_file(scenes: list[VideoScene], durations: list[float], srt_path: str) -> str:
    cursor = 0.0
    blocks = []
    idx = 1
    for scene, dur in zip(scenes, durations):
        text = (scene.voiceover_text or "").strip()
        if text:
            start_str = _format_srt_time(cursor)
            end_str = _format_srt_time(cursor + dur)
            blocks.append(f"{idx}\n{start_str} --> {end_str}\n{text}\n")
            idx += 1
        cursor += dur
    Path(srt_path).write_text("\n".join(blocks), encoding="utf-8")
    return srt_path


def _run_ffmpeg_with_progress(cmd: list[str], total_duration: float, on_progress=None, cancel_check=None):
    full_cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"] + cmd
    proc = subprocess.Popen(
        full_cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    start_ts = time.time()
    err_lines: list[str] = []
    try:
        while True:
            if cancel_check and cancel_check():
                proc.terminate()
                raise RuntimeError("Render cancelled.")

            line = proc.stdout.readline() if proc.stdout else ""
            if not line and proc.poll() is not None:
                break
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("out_time_ms=") and total_duration > 0 and on_progress:
                try:
                    us = int(stripped.split("=", 1)[1])
                    cur_sec = us / 1_000_000.0
                    pct = min(99, max(0, int((cur_sec / total_duration) * 100)))
                    elapsed = time.time() - start_ts
                    eta = (
                        max(0, int((elapsed / max(cur_sec, 0.1)) * (total_duration - cur_sec)))
                        if cur_sec > 0.2
                        else 0
                    )
                    on_progress(pct, eta)
                except Exception:
                    pass
            elif "=" not in stripped:
                err_lines.append(stripped)
                if len(err_lines) > 20:
                    err_lines.pop(0)

        rc = proc.wait()
        if rc != 0:
            err_tail = "\n".join(err_lines[-10:])
            raise RuntimeError(f"FFmpeg failed (code {rc}): {err_tail}".strip())
    finally:
        if proc.stdout:
            proc.stdout.close()


def _build_scene_audio_cmd(
    scene: VideoScene,
    audio_cfg: dict,
    include_audio: bool,
    vf_str: str,
    target_dur: float,
    out_mp4: Path,
) -> list[str]:
    """Build FFmpeg args to normalize a scene's video and mix narration + SFX/ambient tracks."""
    narration_vol = float(audio_cfg.get("narration_volume", 1.0))
    sfx_vol = float(audio_cfg.get("sfx_volume", 0.8))
    ambient_vol = float(audio_cfg.get("ambient_volume", 0.5))
    bgm_vol = float(audio_cfg.get("bgm_volume", 0.25))

    has_vo = (
        include_audio
        and scene.narration_enabled
        and scene.narration_audio_path
        and os.path.exists(scene.narration_audio_path)
    )
    effects = []
    if include_audio:
        for fx in scene.audio_effects or []:
            fpath = fx.get("path", "")
            if fpath and os.path.exists(fpath):
                effects.append(fx)

    if not has_vo and not effects:
        return [
            "-i", scene.generated_video_path,
            "-f", "lavfi",
            "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-vf", vf_str,
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-t", f"{target_dur:.3f}",
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-c:a", "aac",
            "-b:a", "192k",
            str(out_mp4),
        ]

    inputs = [
        "-i", scene.generated_video_path,
        "-f", "lavfi",
        "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
    ]
    filter_parts = [f"[0:v]{vf_str}[v]", f"[1:a]atrim=duration={target_dur:.3f}[base_a]"]
    mix_labels = ["[base_a]"]
    next_idx = 2

    if has_vo:
        inputs.extend(["-i", scene.narration_audio_path])
        filter_parts.append(
            f"[{next_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={narration_vol:.2f}[vo_a]"
        )
        mix_labels.append("[vo_a]")
        next_idx += 1

    for fx_i, fx in enumerate(effects):
        inputs.extend(["-i", fx["path"]])
        kind = fx.get("kind", "sfx")
        cat_mul = {"sfx": sfx_vol, "ambient": ambient_vol, "music": bgm_vol}.get(kind, sfx_vol)
        vol = max(0.0, float(fx.get("volume", 1.0)) * cat_mul)
        delay_ms = max(0, int(round(float(fx.get("offset_sec", 0.0)) * 1000)))
        lbl = f"[fx_{fx_i}]"
        delay_filter = f",adelay={delay_ms}|{delay_ms}" if delay_ms > 0 else ""
        filter_parts.append(
            f"[{next_idx}:a]aresample=48000,aformat=channel_layouts=stereo{delay_filter},volume={vol:.2f}{lbl}"
        )
        mix_labels.append(lbl)
        next_idx += 1

    mix_str = "".join(mix_labels)
    filter_parts.append(
        f"{mix_str}amix=inputs={len(mix_labels)}:duration=first:normalize=0,alimiter=limit=0.95[a]"
    )

    return inputs + [
        "-filter_complex", ";".join(filter_parts),
        "-map", "[v]",
        "-map", "[a]",
        "-t", f"{target_dur:.3f}",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "aac",
        "-b:a", "192k",
        str(out_mp4),
    ]


def _mix_project_bgm(
    src_media: Path,
    out_media: Path,
    audio_cfg: dict,
    total_dur: float,
    audio_only: bool,
    audio_bitrate: str,
    cancel_check=None,
):
    """Mix project-level background music with fades and optional sidechain ducking."""
    bgm_path = audio_cfg.get("bgm_path", "")
    bgm_vol = float(audio_cfg.get("bgm_volume", 0.25))
    bgm_loop = bool(audio_cfg.get("bgm_loop", True))
    fade_in = max(0.0, float(audio_cfg.get("bgm_fade_in", 1.5)))
    fade_out = max(0.0, float(audio_cfg.get("bgm_fade_out", 2.0)))
    ducking = bool(audio_cfg.get("ducking_enabled", True))

    bgm_inputs = ["-stream_loop", "-1", "-i", bgm_path] if bgm_loop else ["-i", bgm_path]
    bgm_chain = [
        f"[1:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total_dur:.3f}",
        f"volume={bgm_vol:.2f}",
    ]
    if fade_in > 0:
        bgm_chain.append(f"afade=t=in:st=0:d={min(fade_in, total_dur):.2f}")
    if fade_out > 0 and total_dur > fade_out:
        fade_st = max(0.0, total_dur - fade_out)
        bgm_chain.append(f"afade=t=out:st={fade_st:.2f}:d={fade_out:.2f}")
    bgm_filter = ",".join(bgm_chain) + "[bgm]"

    if ducking:
        fc = (
            f"{bgm_filter};"
            f"[0:a]asplit=2[fg_main][fg_sc];"
            f"[bgm][fg_sc]sidechaincompress=threshold=0.02:ratio=6:attack=150:release=600[bgm_ducked];"
            f"[fg_main][bgm_ducked]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
        )
    else:
        fc = (
            f"{bgm_filter};"
            f"[0:a][bgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]"
        )

    if audio_only:
        cmd = ["-i", str(src_media)] + bgm_inputs + [
            "-filter_complex", fc,
            "-map", "[aout]",
            "-vn",
            "-b:a", audio_bitrate,
            str(out_media),
        ]
    else:
        cmd = ["-i", str(src_media)] + bgm_inputs + [
            "-filter_complex", fc,
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", audio_bitrate,
            str(out_media),
        ]

    _run_ffmpeg_with_progress(cmd, total_dur, cancel_check=cancel_check)


def validate_render(project: VideoProject, scenes: list[VideoScene], config: RenderConfig) -> list[str]:
    """Return a list of validation errors before rendering."""
    errors: list[str] = []
    if not scenes:
        errors.append("Project has no scenes.")
        return errors

    if not config.audio_only:
        if config.width < 256 or config.height < 256 or config.width % 2 != 0 or config.height % 2 != 0:
            errors.append(f"Invalid export resolution {config.width}×{config.height} (must be even >= 256).")

    for s in scenes:
        if not s.generated_video_path or not os.path.exists(s.generated_video_path):
            errors.append(f"Scene {s.scene_number} ('{s.title}') is missing a generated video clip.")
        if config.include_audio and s.narration_enabled and (s.voiceover_text or "").strip():
            if not s.narration_audio_path or not os.path.exists(s.narration_audio_path):
                errors.append(f"Scene {s.scene_number} ('{s.title}') has narration text but no generated narration.wav.")
        for fx in (s.audio_effects or []):
            fpath = fx.get("path", "")
            if fpath and not os.path.exists(fpath):
                errors.append(f"Scene {s.scene_number} audio effect missing: {fpath}")

    bgm_path = (project.audio_config or {}).get("bgm_path", "")
    if config.include_audio and bgm_path and not os.path.exists(bgm_path):
        errors.append(f"Project background music file not found: {bgm_path}")

    out_dir = Path(config.output_path).parent if config.output_path.strip() else (Path(project.project_dir) / "exports")
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        errors.append(f"Output directory is not writable: {exc}")

    return errors


def preview_mixed_audio(project: VideoProject, scenes: list[VideoScene], out_wav: str, on_status=None) -> RenderResult:
    """Assemble and export the complete mixed soundtrack (narration + SFX + ducked BGM) to a WAV file."""
    cfg = RenderConfig(
        audio_only=True,
        include_audio=True,
        transition=getattr(project, "transition_type", "none") or "none",
        transition_duration=float(getattr(project, "transition_duration", 0.5) or 0.5),
        output_path=out_wav,
    )
    return assemble_project(project, scenes, cfg, on_status=on_status)


def assemble_project(
    project: VideoProject,
    scenes: list[VideoScene],
    config: RenderConfig,
    on_status=None,
    on_progress=None,
    cancel_check=None,
) -> RenderResult:
    valid_scenes = [
        s for s in scenes if s.generated_video_path and os.path.exists(s.generated_video_path)
    ]
    if not valid_scenes:
        return RenderResult(
            success=False,
            error="No generated scene video clips found. Generate scenes first in the Scenes tab.",
        )

    exports_dir = Path(project.project_dir) / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    default_ext = ".mp3" if config.audio_only else ".mp4"
    out_path = config.output_path.strip() or str(exports_dir / f"final_video{default_ext}")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="luna_render_") as tmpdir:
        tmp = Path(tmpdir)
        norm_clips: list[Path] = []
        norm_durs: list[float] = []

        total_scenes = len(valid_scenes)
        for idx, scene in enumerate(valid_scenes, start=1):
            if cancel_check and cancel_check():
                return RenderResult(success=False, error="Render cancelled.")

            if on_status:
                on_status(f"Normalizing scene {idx}/{total_scenes} ({scene.title})...")

            clip_dur = probe_duration(scene.generated_video_path) or max(1.0, float(scene.duration))
            has_vo = (
                config.include_audio
                and scene.narration_enabled
                and scene.narration_audio_path
                and os.path.exists(scene.narration_audio_path)
            )
            vo_dur = probe_duration(scene.narration_audio_path) if has_vo else 0.0
            planned_dur = max(0.5, float(scene.duration or clip_dur))
            target_dur = max(planned_dur, vo_dur)

            norm_mp4 = tmp / f"norm_{idx:03d}.mp4"
            vf_parts = []
            trim_start = max(0.0, float(getattr(scene, "trim_start", 0.0) or 0.0))
            if trim_start > 0:
                vf_parts.append(f"trim=start={trim_start:.3f},setpts=PTS-STARTPTS")
            vf_parts.extend([
                f"scale={config.width}:{config.height}:force_original_aspect_ratio=decrease",
                f"pad={config.width}:{config.height}:(ow-iw)/2:(oh-ih)/2:black",
                f"fps={config.fps}",
                "format=yuv420p",
            ])
            effective_clip_dur = max(0.2, clip_dur - trim_start)
            if target_dur > effective_clip_dur + 0.05:
                pad_sec = round(target_dur - effective_clip_dur, 3)
                vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_sec}")
            vf_str = ",".join(vf_parts)

            cmd = _build_scene_audio_cmd(
                scene=scene,
                audio_cfg=project.audio_config or {},
                include_audio=config.include_audio,
                vf_str=vf_str,
                target_dur=target_dur,
                out_mp4=norm_mp4,
            )

            _run_ffmpeg_with_progress(cmd, target_dur, cancel_check=cancel_check)
            norm_clips.append(norm_mp4)
            norm_durs.append(target_dur)

        total_dur = sum(norm_durs)
        audio_cfg = project.audio_config or {}
        has_bgm = (
            config.include_audio
            and bool(audio_cfg.get("bgm_path"))
            and os.path.exists(audio_cfg.get("bgm_path", ""))
        )

        if config.audio_only:
            if on_status:
                on_status("Exporting mixed audio track...")
            concat_txt = tmp / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{c.as_posix()}'" for c in norm_clips),
                encoding="utf-8",
            )
            fg_audio = tmp / "fg_audio.wav"
            cmd = [
                "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-vn", "-af", "alimiter=limit=0.95",
                str(fg_audio),
            ]
            _run_ffmpeg_with_progress(cmd, total_dur, on_progress=on_progress, cancel_check=cancel_check)
            if has_bgm:
                if on_status:
                    on_status("Mixing background music with ducking...")
                _mix_project_bgm(fg_audio, Path(out_path), audio_cfg, total_dur, True, config.audio_bitrate, cancel_check)
            else:
                _run_ffmpeg_with_progress(
                    ["-i", str(fg_audio), "-b:a", config.audio_bitrate, out_path],
                    total_dur,
                    cancel_check=cancel_check,
                )
            if on_progress:
                on_progress(100, 0)
            return RenderResult(success=True, output_path=out_path, duration=total_dur)

        # Assemble video + audio
        if on_status:
            on_status("Assembling final video...")

        concat_mp4 = tmp / "assembled.mp4"
        trans = (config.transition or "none").lower()
        xfade_map = {
            "crossfade": "fade",
            "dissolve": "dissolve",
            "fadeblack": "fadeblack",
            "fadewhite": "fadewhite",
        }
        if trans in xfade_map and len(norm_clips) > 1:
            fade_dur = min(1.5, max(0.2, float(config.transition_duration or 0.5)))
            total_dur = max(0.5, sum(norm_durs) - (len(norm_clips) - 1) * fade_dur)
            inputs = []
            for c in norm_clips:
                inputs.extend(["-i", str(c)])

            v_chains = []
            a_chains = []
            offset = 0.0
            last_v = "[0:v]"
            last_a = "[0:a]"
            xf_name = xfade_map[trans]
            for i in range(1, len(norm_clips)):
                offset += norm_durs[i - 1] - fade_dur
                out_v = f"[v{i}]"
                out_a = f"[a{i}]"
                v_chains.append(
                    f"{last_v}[{i}:v]xfade=transition={xf_name}:duration={fade_dur}:offset={max(0.0, offset):.3f}{out_v}"
                )
                a_chains.append(f"{last_a}[{i}:a]acrossfade=d={fade_dur}{out_a}")
                last_v = out_v
                last_a = out_a

            fc = ";".join(v_chains + a_chains)
            cmd = inputs + [
                "-filter_complex", fc,
                "-map", last_v,
                "-map", last_a,
                "-c:v", config.codec,
                "-preset", "medium",
                "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", config.audio_bitrate,
                str(concat_mp4),
            ]
            _run_ffmpeg_with_progress(cmd, total_dur, on_progress=on_progress, cancel_check=cancel_check)
        else:
            concat_txt = tmp / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{c.as_posix()}'" for c in norm_clips),
                encoding="utf-8",
            )
            cmd = [
                "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-c:v", config.codec,
                "-preset", "medium",
                "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", config.audio_bitrate,
                str(concat_mp4),
            ]
            _run_ffmpeg_with_progress(cmd, total_dur, on_progress=on_progress, cancel_check=cancel_check)

        final_src = concat_mp4
        if config.burn_subtitles:
            srt_path = tmp / "subtitles.srt"
            write_srt_file(valid_scenes, norm_durs, str(srt_path))
            if srt_path.read_text(encoding="utf-8").strip():
                if on_status:
                    on_status("Burning subtitles...")
                esc_srt = str(srt_path).replace("\\", "/").replace(":", "\\:")
                sub_mp4 = tmp / "subtitled.mp4"
                _run_ffmpeg_with_progress(
                    [
                        "-i", str(concat_mp4),
                        "-vf", f"subtitles='{esc_srt}'",
                        "-c:v", config.codec,
                        "-preset", "medium",
                        "-crf", "20",
                        "-c:a", "copy",
                        str(sub_mp4),
                    ],
                    total_dur,
                    cancel_check=cancel_check,
                )
                final_src = sub_mp4

        if not config.include_audio:
            _run_ffmpeg_with_progress(
                ["-i", str(final_src), "-an", "-c:v", "copy", out_path],
                total_dur,
                cancel_check=cancel_check,
            )
        elif has_bgm:
            if on_status:
                on_status("Mixing background music with ducking...")
            _mix_project_bgm(final_src, Path(out_path), audio_cfg, total_dur, False, config.audio_bitrate, cancel_check)
        else:
            import shutil
            shutil.copy2(final_src, out_path)

        if on_progress:
            on_progress(100, 0)
        return RenderResult(
            success=True,
            output_path=out_path,
            duration=probe_duration(out_path) or total_dur,
        )
