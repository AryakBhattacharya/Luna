import json
import os
from pathlib import Path
import re

from audio.audio_telemetry import AudioAnalyzer
from engine.conversation_manager import ConversationManager
from utils.paths import app_data_path, get_config_path, resource_path


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class UIController:
    def __init__(self):
        self.manager = ConversationManager()
        self._stt = None
        self._tts = None
        self._voice_lock = __import__("threading").Lock()
        self.audio_analyzer = AudioAnalyzer(smoothing=0.35)
        self._active_tts_session = None
        self._interrupted_speech = ""
        self.barge_in_enabled = True
        self.continuous_listening_enabled = False
        self.voice_output_enabled = True

    def is_voice_ready(self) -> bool:
        return self._stt is not None and self._tts is not None

    def _ensure_voice(self):
        with self._voice_lock:
            if self._stt is None:
                from audio.stt import SpeechToText
                from audio.wake_word_config import load_wake_word_config
                lang = "en"
                try:
                    from PyQt6.QtCore import QSettings
                    lang = QSettings("Luna", "VoiceSettings").value("stt_language", "en", type=str) or "en"
                except Exception:
                    pass
                mic_dev = load_wake_word_config().mic_device
                self._stt = SpeechToText(device=mic_dev, language=lang)
            if self._tts is None:
                from audio.tts import TextToSpeech
                self._tts = TextToSpeech()
                self._tts.warm()

    def warm_voice_async(self):
        """Pre-load STT + Kokoro TTS in the background so first voice turn is instant."""
        import threading
        threading.Thread(target=self._ensure_voice, daemon=True).start()

    def new_chat(self) -> str:
        return self.manager.new_chat()

    def load_session(self, session_id: str) -> list:
        return self.manager.load_session(session_id)

    def list_sessions(self) -> list:
        return self.manager.list_sessions()

    def delete_session(self, session_id: str):
        self.manager.delete_session(session_id)

    def stop_speaking(self):
        if self._active_tts_session is not None:
            try:
                _, tail = self._active_tts_session.get_interruption_context()
                if tail:
                    self._interrupted_speech = tail
                self._active_tts_session.interrupt()
            except Exception:
                pass
        if self._tts is not None:
            self._tts.stop()

    def get_voice_settings(self):
        if self._tts is not None:
            prof = self._tts.get_active_profile()
            voice = f"profile:{prof.id}"
            use_cloning = (prof.engine == "xtts_v2")
            voice_sample = prof.sample_path or ""
        else:
            from audio.voice_profiles import VoiceProfileManager
            prof = VoiceProfileManager().get_default_profile()
            voice = f"profile:{prof.id}"
            use_cloning = (prof.engine == "xtts_v2")
            voice_sample = prof.sample_path or ""
        device = self._stt.device if self._stt is not None else None
        if device is None:
            try:
                from audio.wake_word_config import load_wake_word_config
                device = load_wake_word_config().mic_device
            except Exception:
                pass
        return voice, device, use_cloning, voice_sample

    def apply_settings(self, voice_choice: str, device, conversation_model: str, stt_language: str = None, wake_word_config=None):
        self._ensure_voice()
        if stt_language is not None and hasattr(self._stt, "set_language"):
            self._stt.set_language(stt_language)
        if voice_choice and voice_choice.startswith("profile:"):
            pid = voice_choice.split("profile:", 1)[1]
            self._tts.set_active_profile(pid)
        elif voice_choice and voice_choice.startswith("clone:"):
            sample_path = voice_choice.split("clone:", 1)[1]
            self._tts.use_voice_cloning = True
            self._tts.voice_sample = sample_path
        elif voice_choice and voice_choice.startswith("edge:"):
            self._tts.use_voice_cloning = False
            self._tts.voice = voice_choice.split("edge:", 1)[1]

        self._stt.device = device
        if wake_word_config is not None:
            from audio.wake_word_config import save_wake_word_config
            wake_word_config.mic_device = device
            save_wake_word_config(wake_word_config)

        read_cfg_path = get_config_path("config/model_config.json")
        if read_cfg_path.exists():
            cfg = json.loads(read_cfg_path.read_text(encoding="utf-8"))
            cfg.setdefault("routing", {}).setdefault("conversation", {})["model"] = conversation_model
            write_cfg_path = app_data_path("config/model_config.json")
            write_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            write_cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
            self.manager.llm.model_config = cfg
            self.manager.llm.routing = cfg.get("routing", {})

    def _prepare_attachment(self, text: str, attachment_path: str):
        if not attachment_path or not os.path.exists(attachment_path):
            return text, None

        ext = Path(attachment_path).suffix.lower()
        if ext in IMAGE_EXTS:
            prompt = text.strip() or "Describe and analyze this image."
            return None, self.manager.llm.analyze_image(attachment_path, prompt)

        content = ""
        try:
            from services.document_parser import parse_document

            parsed = parse_document(attachment_path, max_chars=24000)
            content = parsed.full_text
        except Exception:
            content = ""

        name = os.path.basename(attachment_path)
        if content.strip():
            enriched = (
                f"[Attached file: {name} | path: {attachment_path}]\n"
                f"{content[:16000]}\n\n"
                f"User request: {text or 'Summarize this file.'}"
            )
        else:
            enriched = (
                f"[Attached file path: {attachment_path}]\n"
                f"User request: {text or 'Work with this file.'}"
            )
        return enriched, None

    def process_text(
        self,
        text: str,
        attachment_path: str = None,
        on_step=None,
        approval_callback=None,
        cancel_check=None,
    ):
        enriched, direct_resp = self._prepare_attachment(text, attachment_path)
        if direct_resp is not None:
            self.manager.history.append({"role": "user", "content": text})
            self.manager.history.append({"role": "assistant", "content": direct_resp})
            self.manager.memory_store.add_message("user", text, session_id=self.manager.current_session_id)
            self.manager.memory_store.add_message("assistant", direct_resp, session_id=self.manager.current_session_id)
            return direct_resp
        return self.manager.handle_user_input(
            enriched,
            on_step=on_step,
            approval_callback=approval_callback,
            cancel_check=cancel_check,
        )

    def process_voice(
        self,
        on_user_text=None,
        on_partial=None,
        on_chunk=None,
        on_playback_caption=None,
        on_speaking=None,
        on_barge_in=None,
        on_state=None,
        attachment_path: str = None,
        on_step=None,
        approval_callback=None,
        cancel_check=None,
        initial_audio=None,
    ):
        import threading

        self._ensure_voice()
        if on_state:
            on_state("Listening")
        text = self._stt.listen(
            duration=12.0,
            on_partial=on_partial,
            on_audio_frame=self.audio_analyzer.push_chunk,
            cancel_check=cancel_check,
            initial_audio=initial_audio,
        )
        if not text:
            return None, None

        if on_user_text is not None:
            on_user_text(text)

        enriched, direct_resp = self._prepare_attachment(text, attachment_path)
        if direct_resp is not None:
            if on_chunk is not None:
                on_chunk(direct_resp)
            if on_speaking is not None:
                on_speaking()
            self._tts.speak(direct_resp, wait=True)
            return text, direct_resp

        if on_state:
            on_state("Thinking")

        tts_session = self._tts.create_session(
            on_audio_frame=self.audio_analyzer.push_chunk,
            on_playback_caption=on_playback_caption,
        )
        self._active_tts_session = tts_session
        barge_stop = threading.Event()
        barge_hit = threading.Event()
        sentence_buf = []
        spoke_any = False
        pushed_structured_segments = False

        def _ensure_barge_monitor():
            if self.barge_in_enabled and not spoke_any:
                def _triggered():
                    barge_hit.set()
                    self.stop_speaking()
                    if on_barge_in:
                        on_barge_in()
                self._stt.watch_barge_in(barge_stop, _triggered)

        def _flush_sentence(sentence_or_seg):
            nonlocal spoke_any
            if not self.voice_output_enabled or barge_hit.is_set() or (cancel_check and cancel_check()):
                return
            if isinstance(sentence_or_seg, str):
                s = sentence_or_seg.strip()
                if not s:
                    return
                payload = s
            else:
                if not getattr(sentence_or_seg, "text", "").strip():
                    return
                payload = sentence_or_seg
            _ensure_barge_monitor()
            if not spoke_any and on_speaking is not None:
                on_speaking()
            spoke_any = True
            tts_session.push(payload)

        def _on_surface_ack(seg):
            _flush_sentence(seg)

        def _on_chunk(delta: str):
            if barge_hit.is_set():
                return
            if on_chunk is not None:
                on_chunk(delta)
            sentence_buf.append(delta)
            joined = "".join(sentence_buf)

            # For the very first spoken chunk, flush on clause boundaries (>= 3 words)
            # so TTS synthesis overlaps with LLM streaming!
            split_pat = (
                r"(?<=[.!?,;:—])\s+"
                if (not spoke_any and len(joined.split()) >= 4)
                else r"(?<=[.!?])\s+"
            )
            parts = re.split(split_pat, joined)
            if len(parts) > 1:
                for complete in parts[:-1]:
                    clean = re.sub(r"\[[a-zA-Z_]+(?::[a-zA-Z_]+)?\]\s*", "", complete).strip()
                    if clean:
                        _flush_sentence(clean)
                sentence_buf.clear()
                sentence_buf.append(parts[-1])

        def _combined_cancel():
            return barge_hit.is_set() or (cancel_check() if cancel_check else False)

        interrupted_ctx = self._interrupted_speech
        self._interrupted_speech = ""

        response = self.manager.handle_user_input_stream(
            enriched,
            on_chunk=_on_chunk,
            on_step=on_step,
            approval_callback=approval_callback,
            cancel_check=_combined_cancel,
            interrupted_speech=interrupted_ctx,
            on_surface_ack=_on_surface_ack,
        )
        if sentence_buf and not _combined_cancel():
            tail_clean = re.sub(r"\[[a-zA-Z_]+(?::[a-zA-Z_]+)?\]\s*", "", "".join(sentence_buf)).strip()
            if tail_clean:
                _flush_sentence(tail_clean)

        tts_session.finish()
        barge_stop.set()
        if tts_session.was_interrupted():
            _, tail = tts_session.get_interruption_context()
            if tail:
                self._interrupted_speech = tail
        self._active_tts_session = None
        return text, response
