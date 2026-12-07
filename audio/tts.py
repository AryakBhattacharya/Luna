import asyncio
import os
import queue
import tempfile
import threading
import uuid

from utils.paths import resource_path

import av
import edge_tts
import numpy as np
import sounddevice as sd
import soundfile as sf


class TextToSpeech:
    """
    Non-blocking, interruptible, pre-synthesizing TTS.
    Synthesizes the next sentence while the current one plays so there
    is minimal pause between sentences.
    """

    def __init__(
        self,
        voice: str = "en-US-JennyNeural",
        voice_sample: str = "audio/voices/Starling.wav",
        use_voice_cloning: bool = True,
    ):
        self.voice = voice
        self.use_voice_cloning = use_voice_cloning
        resolved_sample = voice_sample if os.path.exists(voice_sample) else str(resource_path(voice_sample))
        self.voice_sample = resolved_sample if os.path.exists(resolved_sample) else None
        self._xtts = None
        self._stop_event = threading.Event()
        self._done_event = threading.Event()
        self._done_event.set()
        self._tts_lock = threading.Lock()

    def _try_xtts(self, text: str, out_wav: str) -> bool:
        if not self.voice_sample:
            return False
        try:
            os.environ.setdefault("COQUI_TOS_AGREED", "1")
            import torch
            import torchaudio

            def _sf_load(path, *args, **kwargs):
                data, sr = sf.read(path, dtype="float32")
                tensor = torch.from_numpy(data).float()
                tensor = tensor.unsqueeze(0) if tensor.ndim == 1 else tensor.T
                return tensor, sr

            torchaudio.load = _sf_load

            from TTS.api import TTS
            if self._xtts is None:
                hw_device = "cuda" if torch.cuda.is_available() else "cpu"
                self._xtts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(hw_device)
            self._xtts.tts_to_file(
                text=text,
                speaker_wav=self.voice_sample,
                language="en",
                file_path=out_wav,
            )
            return os.path.exists(out_wav)
        except Exception as e:
            print(f"XTTS error ({e}), falling back.")
            return False

    def _speak_pyttsx3(self, text: str):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty("voices") or []
            for v in voices:
                name = (getattr(v, "name", "") or "").lower()
                if "zira" in name or "female" in name or "hazel" in name:
                    engine.setProperty("voice", v.id)
                    break
            engine.setProperty("rate", 180)
            engine.say(text)
            engine.runAndWait()
        except Exception as e:
            print(f"Fallback TTS error: {e}")

    def _synthesize_to_pcm(self, text: str):
        """
        Synthesizes text to (float32_audio_array, sample_rate), or returns None
        if neural synthesis failed.
        """
        tmp_dir = tempfile.gettempdir()
        filename = os.path.join(tmp_dir, f"luna_tts_{uuid.uuid4().hex}.mp3")
        wav_file = os.path.join(tmp_dir, f"luna_tts_{uuid.uuid4().hex}.wav")
        try:
            if self.use_voice_cloning and self._try_xtts(text, wav_file):
                # Read WAV directly via soundfile to avoid PyAV int16/float conversion static
                audio, sample_rate = sf.read(wav_file, dtype="float32")
                return audio, sample_rate

            async def generate():
                communicate = edge_tts.Communicate(text, self.voice)
                await communicate.save(filename)

            asyncio.run(generate())
            if self._stop_event.is_set() or not os.path.exists(filename):
                return None

            container = av.open(filename)
            stream = container.streams.audio[0]
            sample_rate = stream.rate
            frames = []
            for frame in container.decode(stream):
                arr = frame.to_ndarray()
                if arr.ndim == 2:
                    arr = arr.T
                frames.append(arr.astype(np.float32))
            container.close()

            if not frames:
                return None
            audio = np.concatenate(frames, axis=0)
            max_val = np.max(np.abs(audio))
            if max_val > 1.0:
                audio = audio / max_val
            return audio, sample_rate
        except Exception as e:
            print(f"Neural TTS unavailable ({e}), using offline TTS.")
            return None
        finally:
            for p in (filename, wav_file):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass

    def _play_text(self, text: str):
        pcm = self._synthesize_to_pcm(text)
        if self._stop_event.is_set():
            return
        if pcm is not None:
            audio, sample_rate = pcm
            sd.play(audio, samplerate=sample_rate)
            sd.wait()
        else:
            with self._tts_lock:
                self._speak_pyttsx3(text)

    def speak(self, text: str, wait: bool = False):
        if not text or not text.strip():
            return
        self._stop_event.clear()
        self._done_event.clear()

        def run():
            try:
                self._play_text(text)
            finally:
                self._done_event.set()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        if wait:
            self._done_event.wait()

    def create_session(self):
        """
        Creates a pipelined TTS session: sentence N+1 synthesizes while
        sentence N plays, eliminating gaps between sentences.
        """
        self._stop_event.clear()
        text_q = queue.Queue()
        audio_q = queue.Queue(maxsize=4)

        def _synth_worker():
            while True:
                item = text_q.get()
                if item is None or self._stop_event.is_set():
                    audio_q.put(None)
                    return
                pcm = self._synthesize_to_pcm(item)
                audio_q.put((item, pcm))

        def _play_worker():
            while True:
                item = audio_q.get()
                if item is None or self._stop_event.is_set():
                    return
                raw_text, pcm = item
                if pcm is not None:
                    audio, sr = pcm
                    sd.play(audio, samplerate=sr)
                    sd.wait()
                else:
                    with self._tts_lock:
                        self._speak_pyttsx3(raw_text)

        st = threading.Thread(target=_synth_worker, daemon=True)
        pt = threading.Thread(target=_play_worker, daemon=True)
        st.start()
        pt.start()

        class _Session:
            def push(self_sess, sentence: str):
                if sentence and sentence.strip():
                    text_q.put(sentence.strip())

            def finish(self_sess):
                text_q.put(None)
                pt.join()

        return _Session()

    def wait_until_done(self, timeout: float = None):
        self._done_event.wait(timeout=timeout)

    def stop(self):
        self._stop_event.set()
        self._done_event.set()
        try:
            sd.stop()
        except Exception:
            pass
