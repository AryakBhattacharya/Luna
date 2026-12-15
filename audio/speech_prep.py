from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


SUPPORTED_EMOTIONS = (
    "happy",
    "excited",
    "curious",
    "calm",
    "thoughtful",
    "concerned",
    "sad",
    "frustrated",
    "playful",
    "affectionate",
    "serious",
    "reassuring",
    "whispering",
    "neutral",
)

SUPPORTED_REGISTERS = ("casual", "polite", "serious", "warm", "whisper")

_TAG_RE = re.compile(r"\[([a-zA-Z_]+)(?::([a-zA-Z_]+))?\]\s*")

# Prosody offsets: (rate_pct, pitch_hz, base_pause_s)
EMOTION_PROSODY_MAP: Dict[str, Tuple[int, int, float]] = {
    "neutral": (0, 0, 0.24),
    "happy": (6, 4, 0.24),
    "excited": (11, 7, 0.22),
    "curious": (4, 4, 0.34),
    "calm": (-3, -1, 0.30),
    "thoughtful": (-7, -1, 0.40),
    "concerned": (-6, -2, 0.36),
    "sad": (-10, -4, 0.42),
    "frustrated": (5, -3, 0.26),
    "playful": (7, 5, 0.24),
    "affectionate": (-4, 3, 0.32),
    "serious": (-6, -4, 0.30),
    "reassuring": (-4, 1, 0.34),
    "whispering": (-10, -2, 0.36),
}

REGISTER_PROSODY_MAP: Dict[str, Tuple[int, int]] = {
    "casual": (0, 0),
    "polite": (-2, 1),
    "serious": (-5, -3),
    "warm": (-3, 2),
    "whisper": (-9, -2),
}


@dataclass
class PreparedSpeechSegment:
    text: str
    emotion: str = "neutral"
    register: str = "casual"
    pause_after: float = 0.24
    rate_pct: int = 0
    pitch_hz: int = 0
    speed_factor: float = 1.0
    applied_controls: List[str] = field(default_factory=list)


def infer_sentence_emotion(sentence: str, default_emotion: str = "neutral") -> str:
    """
    Infer sentence-level emotion from lexical and punctuation cues so a
    multi-sentence response can transition naturally between emotions.
    """
    s = (sentence or "").strip()
    low = s.lower()
    if not s:
        return default_emotion

    if s.endswith("?") and any(w in low for w in ("really", "wait", "why", "how", "what if", "wonder", "curious")):
        return "curious"
    if s.endswith("?"):
        return "curious"
    if any(w in low for w in ("sorry", "worried", "careful", "rough", "tough", "hang in there", "are you okay")):
        return "concerned"
    if any(w in low for w in ("don't worry", "it's okay", "we've got this", "take your time", "no rush")):
        return "reassuring"
    if any(w in low for w in ("awesome", "love that", "brilliant", "can't wait", "amazing")) or s.count("!") >= 1:
        return "excited" if "!" in s else "happy"
    if any(w in low for w in ("honestly", "tease", "kidding", "haha", "funny", "bold of you")):
        return "playful"
    if any(w in low for w in ("hmm", "let me think", "interesting", "consider", "depends")):
        return "thoughtful"
    if any(w in low for w in ("listen", "important", "strictly", "must", "critical")):
        return "serious"
    if "..." in s or "—" in s:
        return "thoughtful"
    return default_emotion if default_emotion in SUPPORTED_EMOTIONS else "neutral"


def normalize_for_speech(text: str) -> str:
    """Clean markdown artifacts and normalize punctuation for natural rhythm."""
    t = (text or "").strip()
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


class SpeechPrepPipeline:
    """
    Intermediate speech preparation pipeline:
    LLM Response -> Emotion Detection -> Speech Segmentation -> Prosody Preparation
    """

    @staticmethod
    def prepare(
        raw_text: str,
        default_emotion: str = "neutral",
        default_register: str = "casual",
        base_speed: float = 1.0,
        intensity: float = 0.8,
        pitch_offset_hz: int = 0,
        engine_capabilities: Optional[Dict[str, bool]] = None,
    ) -> Tuple[str, List[PreparedSpeechSegment]]:
        caps = engine_capabilities or {}
        text = (raw_text or "").strip()
        if not text:
            return "", []

        # Extract any explicit [register:emotion] or [emotion] tags first
        tagged_chunks: List[Tuple[str, str, str]] = []
        cur_reg = default_register if default_register in SUPPORTED_REGISTERS else "casual"
        cur_emo = default_emotion if default_emotion in SUPPORTED_EMOTIONS else "neutral"

        pos = 0
        had_tags = False
        for m in _TAG_RE.finditer(text):
            had_tags = True
            chunk = text[pos:m.start()].strip()
            if chunk:
                tagged_chunks.append((chunk, cur_emo, cur_reg))
            first = m.group(1).lower()
            second = m.group(2).lower() if m.group(2) else None
            if second:
                cur_reg = first if first in SUPPORTED_REGISTERS else "casual"
                cur_emo = second if second in SUPPORTED_EMOTIONS else "neutral"
            else:
                cur_emo = first if first in SUPPORTED_EMOTIONS else "neutral"
            pos = m.end()

        tail = text[pos:].strip()
        if tail:
            tagged_chunks.append((tail, cur_emo, cur_reg))

        clean_parts: List[str] = []
        prepared: List[PreparedSpeechSegment] = []

        for chunk_text, chunk_emo, chunk_reg in tagged_chunks:
            clean_chunk = normalize_for_speech(chunk_text)
            if not clean_chunk:
                continue
            clean_parts.append(clean_chunk)

            # Split into sentences so emotions & rhythm vary per sentence
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_chunk) if s.strip()]
            for sent in sentences:
                sent_emo = chunk_emo if had_tags else infer_sentence_emotion(sent, default_emotion=chunk_emo)
                er, ep, base_pause = EMOTION_PROSODY_MAP.get(sent_emo, (0, 0, 0.24))
                rr, rp = REGISTER_PROSODY_MAP.get(chunk_reg, (0, 0))

                rate_pct = int(round((er + rr) * intensity + (base_speed - 1.0) * 100))
                rate_pct = max(-35, min(35, rate_pct))
                pitch_hz = int(round((ep + rp) * intensity + pitch_offset_hz))
                pitch_hz = max(-15, min(15, pitch_hz))
                speed_factor = max(0.75, min(1.35, base_speed + (er + rr) * intensity * 0.006))

                pause_after = base_pause
                if sent.endswith("?"):
                    pause_after = max(pause_after, 0.34)
                elif sent.endswith("..."):
                    pause_after = max(pause_after, 0.42)

                applied = ["text_rhythm", "pauses"]
                if caps.get("rate_prosody"):
                    applied.append("rate")
                if caps.get("pitch_prosody"):
                    applied.append("pitch")

                prepared.append(
                    PreparedSpeechSegment(
                        text=sent,
                        emotion=sent_emo,
                        register=chunk_reg,
                        pause_after=round(pause_after, 2),
                        rate_pct=rate_pct,
                        pitch_hz=pitch_hz,
                        speed_factor=round(speed_factor, 3),
                        applied_controls=applied,
                    )
                )

        return " ".join(clean_parts).strip(), prepared
