import json
import os
from pathlib import Path
import re

from engine.conversation_manager import ConversationManager
from utils.paths import app_data_path, get_config_path, resource_path


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class UIController:
    def __init__(self):
        self.manager = ConversationManager()
        self._stt = None
        self._tts = None

    def _ensure_voice(self):
        if self._stt is None:
            from audio.stt import SpeechToText
            self._stt = SpeechToText()
        if self._tts is None:
            from audio.tts import TextToSpeech
            self._tts = TextToSpeech()

    def new_chat(self) -> str:
        return self.manager.new_chat()

    def load_session(self, session_id: str) -> list:
        return self.manager.load_session(session_id)

    def list_sessions(self) -> list:
        return self.manager.list_sessions()

    def delete_session(self, session_id: str):
        self.manager.delete_session(session_id)

    def stop_speaking(self):
        if self._tts is not None:
            self._tts.stop()

    def get_voice_settings(self):
        voice = self._tts.voice if self._tts is not None else "en-US-JennyNeural"
        use_cloning = self._tts.use_voice_cloning if self._tts is not None else True
        voice_sample = (
            self._tts.voice_sample
            if self._tts is not None
            else str(resource_path("audio/voices/Starling.wav"))
        )
        device = self._stt.device if self._stt is not None else None
        return voice, device, use_cloning, voice_sample

    def apply_settings(self, voice_choice: str, device, conversation_model: str):
        self._ensure_voice()
        if voice_choice and voice_choice.startswith("clone:"):
            sample_path = voice_choice.split("clone:", 1)[1]
            self._tts.use_voice_cloning = True
            self._tts.voice_sample = sample_path
        elif voice_choice and voice_choice.startswith("edge:"):
            self._tts.use_voice_cloning = False
            self._tts.voice = voice_choice.split("edge:", 1)[1]

        self._stt.device = device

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
        if ext == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(attachment_path)
                content = "\n".join((p.extract_text() or "") for p in reader.pages[:10])
            except Exception:
                content = ""
        else:
            try:
                with open(attachment_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read(8000)
            except Exception:
                content = ""

        name = os.path.basename(attachment_path)
        if content.strip():
            enriched = (
                f"[Attached file: {name} | path: {attachment_path}]\n"
                f"{content[:8000]}\n\n"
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
        on_chunk=None,
        on_speaking=None,
        attachment_path: str = None,
        on_step=None,
        approval_callback=None,
        cancel_check=None,
    ):
        self._ensure_voice()
        text = self._stt.listen(duration=12.0)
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

        tts_session = self._tts.create_session()
        sentence_buf = []
        spoke_any = False

        def _flush_sentence(sentence: str):
            nonlocal spoke_any
            s = sentence.strip()
            if not s:
                return
            if not spoke_any and on_speaking is not None:
                on_speaking()
            spoke_any = True
            tts_session.push(s)

        def _on_chunk(delta: str):
            if on_chunk is not None:
                on_chunk(delta)
            sentence_buf.append(delta)
            joined = "".join(sentence_buf)
            parts = re.split(r"(?<=[.!?])\s+", joined)
            if len(parts) > 1:
                for complete in parts[:-1]:
                    _flush_sentence(complete)
                sentence_buf.clear()
                sentence_buf.append(parts[-1])

        response = self.manager.handle_user_input_stream(
            enriched,
            on_chunk=_on_chunk,
            on_step=on_step,
            approval_callback=approval_callback,
            cancel_check=cancel_check,
        )
        if sentence_buf:
            _flush_sentence("".join(sentence_buf))

        tts_session.finish()
        return text, response
