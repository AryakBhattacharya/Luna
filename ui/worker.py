import threading
from PyQt6.QtCore import QThread, pyqtSignal


class _AgentWorkerMixin:
    """Shared cancellation and thread-safe UI approval gate helpers for workers."""

    def _init_agent_controls(self):
        self._cancelled = False
        self._approval_event = threading.Event()
        self._approval_result = False

    def cancel(self):
        self._cancelled = True
        self._approval_result = False
        self._approval_event.set()

    def is_cancelled(self) -> bool:
        return self._cancelled

    def provide_approval(self, approved: bool):
        self._approval_result = bool(approved)
        self._approval_event.set()

    def _request_approval(self, tool_name: str, args: dict, tier: int, description: str) -> bool:
        if self._cancelled:
            return False
        self._approval_event.clear()
        self._approval_result = False
        self.approval_requested.emit(tool_name, args or {}, tier, description)
        while not self._approval_event.wait(timeout=0.15):
            if self._cancelled or self.isInterruptionRequested():
                return False
        return bool(self._approval_result) and not self._cancelled


class Worker(QThread, _AgentWorkerMixin):
    finished = pyqtSignal(object)
    step_updated = pyqtSignal(str)
    approval_requested = pyqtSignal(str, dict, int, str)

    def __init__(self, controller, text, attachment_path=None):
        super().__init__()
        self._init_agent_controls()
        self.controller = controller
        self.text = text
        self.attachment_path = attachment_path

    def run(self):
        response = self.controller.process_text(
            self.text,
            attachment_path=self.attachment_path,
            on_step=self.step_updated.emit,
            approval_callback=self._request_approval,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(response)


class VoiceWarmupWorker(QThread):
    """Loads STT and TTS models on demand when Voice Mode is activated."""

    finished = pyqtSignal(str)

    def __init__(self, controller):
        super().__init__()
        self.controller = controller

    def run(self):
        err = ""
        try:
            self.controller._ensure_voice()
        except Exception as exc:
            err = str(exc)
        self.finished.emit(err)


class VoiceWorker(QThread, _AgentWorkerMixin):
    user_text_ready = pyqtSignal(str)
    partial_received = pyqtSignal(str)
    chunk_received = pyqtSignal(str)
    playback_caption_updated = pyqtSignal(str)
    speaking_started = pyqtSignal()
    barge_in_detected = pyqtSignal()
    state_changed = pyqtSignal(str)
    step_updated = pyqtSignal(str)
    approval_requested = pyqtSignal(str, dict, int, str)
    finished = pyqtSignal(object, object)

    def __init__(self, controller, attachment_path=None, initial_audio=None):
        super().__init__()
        self._init_agent_controls()
        self.controller = controller
        self.attachment_path = attachment_path
        self.initial_audio = initial_audio

    def run(self):
        try:
            text, response = self.controller.process_voice(
                on_user_text=self.user_text_ready.emit,
                on_partial=self.partial_received.emit,
                on_chunk=self.chunk_received.emit,
                on_playback_caption=self.playback_caption_updated.emit,
                on_speaking=self.speaking_started.emit,
                on_barge_in=self.barge_in_detected.emit,
                on_state=self.state_changed.emit,
                attachment_path=self.attachment_path,
                on_step=self.step_updated.emit,
                approval_callback=self._request_approval,
                cancel_check=self.is_cancelled,
                initial_audio=self.initial_audio,
            )
            self.finished.emit(text, response)
        except Exception:
            from utils.logger import get_logger
            get_logger("worker.voice").exception("Unhandled exception in VoiceWorker")
            self.finished.emit(None, None)


class GoogleAuthWorker(QThread):
    finished = pyqtSignal(dict)

    def run(self):
        from services.google_auth import sign_in_interactive
        status = sign_in_interactive()
        self.finished.emit(status)


class WakeWordWorker(QThread):
    wake_detected = pyqtSignal(object)
    state_changed = pyqtSignal(str)

    def __init__(self, start_paused: bool = False):
        super().__init__()
        self._engine = None
        self._start_paused = start_paused

    def run(self):
        try:
            from audio.wake_word import WakeWordEngine
            self._engine = WakeWordEngine(
                start_paused=self._start_paused,
                on_state_change=lambda _old, new, _reason: self.state_changed.emit(new.value),
            )
            self._engine.initialize()
            while not self.isInterruptionRequested():
                event = self._engine.listen_for_wake()
                if event is not None and not self.isInterruptionRequested():
                    self.wake_detected.emit(event)
        except Exception:
            from utils.logger import get_logger
            get_logger("worker.wake_word").exception("Unhandled exception in WakeWordWorker")

    def reload_config(self, cfg):
        if self._engine is not None:
            self._engine.reload_config(cfg)

    def notify_response_playback(self):
        if self._engine is not None:
            self._engine.notify_response_playback()

    def notify_voice_session_ended(self):
        if self._engine is not None:
            self._engine.notify_voice_session_ended()

    def pause(self):
        self._start_paused = True
        if self._engine is not None:
            self._engine.pause()

    def resume(self):
        self._start_paused = False
        if self._engine is not None:
            self._engine.resume()

    def stop(self):
        self.requestInterruption()
        if self._engine is not None:
            self._engine.stop()


class ProactiveReminderWorker(QThread):
    """
    Periodically checks Google Calendar (when connected) and emits
    a reminder 10 minutes before an upcoming event.
    """

    reminder_signal = pyqtSignal(str)

    def __init__(self, interval_seconds: int = 300):
        super().__init__()
        self.interval_seconds = interval_seconds
        self._notified_ids = set()

    def run(self):
        from datetime import datetime, timedelta
        import dateparser
        from services.google_auth import is_connected

        while not self.isInterruptionRequested():
            if is_connected():
                try:
                    from services.google_calendar import GoogleCalendarService
                    cal = GoogleCalendarService()
                    now = datetime.now().astimezone()
                    soon = now + timedelta(minutes=12)
                    res = cal.service.events().list(
                        calendarId="primary",
                        timeMin=now.isoformat(),
                        timeMax=soon.isoformat(),
                        maxResults=5,
                        singleEvents=True,
                        orderBy="startTime",
                    ).execute()
                    for ev in res.get("items", []):
                        ev_id = ev.get("id")
                        if ev_id in self._notified_ids:
                            continue
                        start_str = ev.get("start", {}).get("dateTime")
                        if not start_str:
                            continue
                        dt = dateparser.parse(start_str)
                        if dt and now <= dt <= now + timedelta(minutes=10):
                            self._notified_ids.add(ev_id)
                            title = ev.get("summary", "Upcoming event")
                            self.reminder_signal.emit(f"Reminder: '{title}' starts in under 10 minutes.")
                except Exception:
                    pass

            for _ in range(self.interval_seconds):
                if self.isInterruptionRequested():
                    return
                self.msleep(1000)


class MediaDownloadWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(float, str)
    finished = pyqtSignal(object)

    def __init__(self, url: str, output_dir: str, format_key: str, cookies_browser: str = "None"):
        super().__init__()
        self.url = url
        self.output_dir = output_dir
        self.format_key = format_key
        self.cookies_browser = cookies_browser
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.media_downloader import download_media

        result = download_media(
            self.url,
            output_dir=self.output_dir,
            format_key=self.format_key,
            cookies_browser=self.cookies_browser,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)


class ImageGenWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int)
    finished = pyqtSignal(object)

    def __init__(
        self,
        prompt: str,
        model_name: str,
        pipeline_type: str = "sdxl",
        negative_prompt: str = "",
        width: int = 1024,
        height: int = 1024,
        steps: int = 25,
        cfg: float = 6.5,
        seed: int = -1,
        sampler_name: str = "dpmpp_2m",
        scheduler: str = "karras",
        reference_image_path: str = "",
        denoise: float = 0.62,
        output_dir: str = "",
    ):
        super().__init__()
        self.prompt = prompt
        self.model_name = model_name
        self.pipeline_type = pipeline_type
        self.negative_prompt = negative_prompt
        self.width = width
        self.height = height
        self.steps = steps
        self.cfg = cfg
        self.seed = seed
        self.sampler_name = sampler_name
        self.scheduler = scheduler
        self.reference_image_path = reference_image_path
        self.denoise = denoise
        self.output_dir = output_dir
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.image_generator import generate_image

        result = generate_image(
            prompt=self.prompt,
            model_name=self.model_name,
            pipeline_type=self.pipeline_type,
            negative_prompt=self.negative_prompt,
            width=self.width,
            height=self.height,
            steps=self.steps,
            cfg=self.cfg,
            seed=self.seed,
            sampler_name=self.sampler_name,
            scheduler=self.scheduler,
            reference_image_path=self.reference_image_path,
            denoise=self.denoise,
            output_dir=self.output_dir,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)


class VideoGenWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int)
    finished = pyqtSignal(object)

    def __init__(
        self,
        prompt: str,
        model_name: str,
        pipeline_type: str = "wan",
        negative_prompt: str = "",
        start_image_path: str = "",
        width: int = 832,
        height: int = 480,
        length: int = 49,
        fps: int = 16,
        steps: int = 20,
        cfg: float = 5.0,
        seed: int = -1,
        output_dir: str = "",
        upscale_720p: bool = False,
    ):
        super().__init__()
        self.prompt = prompt
        self.model_name = model_name
        self.pipeline_type = pipeline_type
        self.negative_prompt = negative_prompt
        self.start_image_path = start_image_path
        self.width = width
        self.height = height
        self.length = length
        self.fps = fps
        self.steps = steps
        self.cfg = cfg
        self.seed = seed
        self.output_dir = output_dir
        self.upscale_720p = upscale_720p
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.video_generator import generate_video

        result = generate_video(
            prompt=self.prompt,
            model_name=self.model_name,
            pipeline_type=self.pipeline_type,
            negative_prompt=self.negative_prompt,
            start_image_path=self.start_image_path,
            width=self.width,
            height=self.height,
            length=self.length,
            fps=self.fps,
            steps=self.steps,
            cfg=self.cfg,
            seed=self.seed,
            sampler_name=self.sampler_name,
            scheduler=self.scheduler,
            reference_image_path=self.reference_image_path,
            denoise=self.denoise,
            output_dir=self.output_dir,
            upscale_720p=self.upscale_720p,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)


class SceneBatchGenWorker(QThread):
    """Sequentially generates one or more project scenes via ComfyUI."""

    scene_started = pyqtSignal(str)
    scene_status = pyqtSignal(str, str)
    scene_progress = pyqtSignal(str, int, int)
    scene_finished = pyqtSignal(str, object)
    batch_finished = pyqtSignal(int, int)

    def __init__(self, project_id: str, scene_ids: list[str], upscale_720p: bool = False):
        super().__init__()
        self.project_id = project_id
        self.scene_ids = list(scene_ids)
        self.upscale_720p = upscale_720p
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        import shutil
        from services.prompt_builder import PromptBuilder
        from services.video_generator import generate_video
        from services.video_studio_store import VideoStudioStore

        store = VideoStudioStore()
        project = store.get_project(self.project_id)
        if not project:
            self.batch_finished.emit(0, len(self.scene_ids))
            return

        ok_count = 0
        fail_count = 0

        for idx, sid in enumerate(self.scene_ids):
            if self._cancelled:
                break

            scene = store.get_scene(sid)
            if not scene or scene.locked:
                continue

            store.update_scene(sid, status="processing")
            self.scene_started.emit(sid)
            self.scene_status.emit(sid, f"Starting Scene {scene.scene_number}...")

            sdir = store.scene_dir(project, scene.scene_number)
            full_prompt = PromptBuilder.build_scene_prompt(project, scene)
            neg = PromptBuilder.build_negative_prompt(project, scene)
            ref_img = PromptBuilder.resolve_reference_image(project, scene)
            is_last = idx == len(self.scene_ids) - 1

            result = generate_video(
                prompt=full_prompt,
                model_name=scene.model_name or project.default_model,
                pipeline_type=scene.pipeline_type or project.default_pipeline,
                negative_prompt=neg,
                start_image_path=ref_img,
                width=scene.width,
                height=scene.height,
                length=scene.frame_count,
                fps=scene.fps,
                steps=scene.steps,
                cfg=scene.cfg,
                seed=scene.seed,
                output_dir=str(sdir),
                unload_ollama=(idx == 0),
                free_comfy_after=is_last,
                on_status=lambda msg, _sid=sid: self.scene_status.emit(_sid, msg),
                on_progress=lambda step, total, _sid=sid: self.scene_progress.emit(_sid, step, total),
                cancel_check=self.is_cancelled,
            )

            if result.success and result.file_path:
                target_mp4 = sdir / "generated.mp4"
                try:
                    if str(result.file_path) != str(target_mp4):
                        shutil.copy2(result.file_path, target_mp4)
                except Exception:
                    target_mp4 = result.file_path
                store.update_scene(
                    sid,
                    generated_video_path=str(target_mp4),
                    status="completed",
                )
                ok_count += 1
            else:
                new_status = "cancelled" if self._cancelled else "failed"
                store.update_scene(sid, status=new_status)
                fail_count += 1

            self.scene_finished.emit(sid, result)

        self.batch_finished.emit(ok_count, fail_count)


class VoiceoverWorker(QThread):
    """Synthesizes voiceover WAVs for one or more scenes or a voice preview."""

    status_updated = pyqtSignal(str)
    scene_finished = pyqtSignal(str, object)
    finished = pyqtSignal(int, int)

    def __init__(
        self,
        tasks: list[dict],
        engine: str = "kokoro",
        voice_id: str = "af_heart",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        pronunciation_overrides: str = "",
        export_mp3: bool = False,
    ):
        super().__init__()
        self.tasks = tasks
        self.engine = engine
        self.voice_id = voice_id
        self.sample_path = sample_path
        self.language = language
        self.speed = speed
        self.pronunciation_overrides = pronunciation_overrides
        self.export_mp3 = export_mp3
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        from services.video_studio_store import VideoStudioStore
        from services.voiceover_service import VoiceoverService

        svc = VoiceoverService()
        store = VideoStudioStore()
        ok_count = 0
        fail_count = 0

        for task in self.tasks:
            if self._cancelled:
                break
            sid = task.get("scene_id", "")
            text = task.get("text", "")
            out_wav = task["out_wav"]
            scene_dur = float(task.get("scene_duration", 0.0))

            res = svc.synthesize(
                text=text,
                out_wav=out_wav,
                engine=self.engine,
                voice_id=self.voice_id,
                sample_path=self.sample_path,
                language=self.language,
                speed=self.speed,
                pronunciation_overrides=self.pronunciation_overrides,
                export_mp3=self.export_mp3,
                on_status=self.status_updated.emit,
            )
            res.scene_duration = scene_dur
            res.exceeds_scene = res.success and scene_dur > 0 and res.duration > scene_dur

            if res.success:
                ok_count += 1
                if sid:
                    store.update_scene(
                        sid,
                        voiceover_text=text,
                        narration_audio_path=res.file_path,
                        narration_duration=res.duration,
                        narration_engine=self.engine,
                        narration_voice_id=self.voice_id or self.sample_path,
                        narration_speed=self.speed,
                    )
            else:
                fail_count += 1

            self.scene_finished.emit(sid, res)

        svc.unload_all()
        self.finished.emit(ok_count, fail_count)


class RenderWorker(QThread):
    """Runs FFmpeg multi-scene assembly & export in the background."""

    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int)
    finished = pyqtSignal(object)

    def __init__(self, project_id: str, config):
        super().__init__()
        self.project_id = project_id
        self.config = config
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.video_assembler import RenderResult, assemble_project
        from services.video_studio_store import VideoStudioStore

        store = VideoStudioStore()
        project = store.get_project(self.project_id)
        if not project:
            self.finished.emit(RenderResult(success=False, error="Project not found."))
            return

        scenes = store.list_scenes(self.project_id)
        try:
            res = assemble_project(
                project,
                scenes,
                self.config,
                on_status=self.status_updated.emit,
                on_progress=self.progress_updated.emit,
                cancel_check=self.is_cancelled,
            )
            if res.success and not self.config.audio_only and self.config.include_audio:
                store.update_project(self.project_id, final_video_path=res.output_path)
            self.finished.emit(res)
        except Exception as exc:
            self.finished.emit(RenderResult(success=False, error=str(exc)))


class ScriptToVideoWorker(QThread):
    """Runs the full Script -> Scenes -> Clips -> Narration -> FFmpeg Render pipeline."""

    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int)
    finished = pyqtSignal(object)

    def __init__(self, config):
        super().__init__()
        self.config = config
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.script_to_video import ScriptToVideoResult, run_script_to_video
        from services.video_studio_store import VideoStudioStore

        store = VideoStudioStore()
        try:
            res = run_script_to_video(
                store,
                self.config,
                on_status=self.status_updated.emit,
                on_progress=self.progress_updated.emit,
                cancel_check=self.is_cancelled,
            )
            self.finished.emit(res)
        except Exception as exc:
            self.finished.emit(ScriptToVideoResult(success=False, error=str(exc)))


class MusicGenWorker(QThread):
    """Generates background music locally via MusicGen in the background."""

    status_updated = pyqtSignal(str)
    finished = pyqtSignal(object)

    def __init__(
        self,
        prompt: str,
        out_wav: str,
        genre: str = "Cinematic",
        mood: str = "Mysterious",
        instrumentation: str = "",
        tempo: str = "Moderate",
        duration_sec: float = 15.0,
        intensity: str = "Medium",
    ):
        super().__init__()
        self.prompt = prompt
        self.out_wav = out_wav
        self.genre = genre
        self.mood = mood
        self.instrumentation = instrumentation
        self.tempo = tempo
        self.duration_sec = duration_sec
        self.intensity = intensity
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.music_generator import MusicGenResult, MusicGeneratorService

        svc = MusicGeneratorService()
        try:
            res = svc.generate_music(
                prompt=self.prompt,
                out_wav=self.out_wav,
                genre=self.genre,
                mood=self.mood,
                instrumentation=self.instrumentation,
                tempo=self.tempo,
                duration_sec=self.duration_sec,
                intensity=self.intensity,
                on_status=self.status_updated.emit,
                cancel_check=self.is_cancelled,
            )
            self.finished.emit(res)
        except Exception as exc:
            self.finished.emit(MusicGenResult(success=False, error=str(exc)))


class MediaJobWorker(QThread):
    """Executes a persistent conversational media job independently of chat."""

    job_updated = pyqtSignal(object)
    job_finished = pyqtSignal(object)

    def __init__(self, job_id: str):
        super().__init__()
        self.job_id = job_id
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.media_controller import MediaController

        ctrl = MediaController()
        final_job = ctrl.execute_job(
            self.job_id,
            on_job_update=self.job_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.job_finished.emit(final_job)


class ResearchWorker(QThread):
    """Runs DeepResearchPipeline asynchronously without blocking the UI."""

    step_updated = pyqtSignal(str)
    finished = pyqtSignal(object)

    def __init__(self, llm_client, memory_store, query: str, mode: str):
        super().__init__()
        self.llm_client = llm_client
        self.memory_store = memory_store
        self.query = query
        self.mode = mode

    def run(self):
        from services.web_research import DeepResearchPipeline, ResearchReport

        try:
            pipe = DeepResearchPipeline(self.llm_client, memory_store=self.memory_store)
            report = pipe.run(self.query, mode=self.mode, on_step=self.step_updated.emit)
            self.finished.emit(report)
        except Exception as exc:
            self.finished.emit(
                ResearchReport(
                    query=self.query,
                    mode=self.mode,
                    markdown=f"Research failed: {exc}",
                    sources=[],
                )
            )
