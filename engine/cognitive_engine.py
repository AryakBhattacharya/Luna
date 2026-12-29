from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


NORMALIZED_EMOTIONS = (
    "neutral",
    "curious",
    "amused",
    "happy",
    "excited",
    "playful",
    "caring",
    "concerned",
    "serious",
    "skeptical",
    "thoughtful",
    "warm",
    "frustrated",
    "surprised",
)

NORMALIZED_REGISTERS = ("casual", "polite", "serious", "warm", "whisper")

_TAG_RE = re.compile(r"\[([a-zA-Z_]+)(?::([a-zA-Z_]+))?\]\s*")

_UNFINISHED_RE = re.compile(
    r"(?:\b(and|but|so|because|or|if|when|wait|uh|um|like)\s*$|\.\.\.$|—$)",
    re.IGNORECASE,
)


@dataclass
class SpeechSegment:
    """Normalized provider-agnostic speech segment for TTS & synchronization."""
    text: str
    emotion: str = "neutral"
    register: str = "casual"
    pause_after: float = 0.28
    audio_status: str = "pending"


@dataclass
class SurfaceDecision:
    """Output of the fast Surface Layer reflex check."""
    status: str = "ok"          # ok | unfinished | not_for_me
    intent: str = "general"     # greeting | question | emotional | opinion | unfinished | continuation | general
    mode: str = "think"         # say | say+think | think
    acknowledgement: str = ""
    emotion: str = "neutral"
    register: str = "casual"


def normalize_emotion_tag(raw_first: str, raw_second: Optional[str] = None) -> Tuple[str, str]:
    """
    Normalize [register:emotion] or [emotion] tags into (register, emotion).
    Falls back safely to ('casual', 'neutral').
    """
    if raw_second:
        reg = raw_first.lower().strip()
        emo = raw_second.lower().strip()
    else:
        reg = "casual"
        emo = raw_first.lower().strip()

    if reg not in NORMALIZED_REGISTERS:
        reg = "casual"
    if emo not in NORMALIZED_EMOTIONS:
        alias = {
            "smile": "warm",
            "laughing": "amused",
            "shy": "warm",
            "sad": "concerned",
            "worried": "concerned",
            "angry": "serious",
            "cold": "serious",
            "calm": "neutral",
            "surprise": "surprised",
        }.get(emo, "neutral")
        emo = alias
    return reg, emo


def parse_speech_segments(
    raw_text: str,
    default_emotion: str = "neutral",
    default_register: str = "casual",
) -> Tuple[str, List[SpeechSegment]]:
    """
    Parse optional [register:emotion] or [emotion] tags from DeepLayer output.
    Returns (clean_display_text, list_of_SpeechSegment).
    """
    text = (raw_text or "").strip()
    if not text:
        return "", []

    segments: List[SpeechSegment] = []
    clean_parts: List[str] = []

    current_reg = default_register if default_register in NORMALIZED_REGISTERS else "casual"
    current_emo = default_emotion if default_emotion in NORMALIZED_EMOTIONS else "neutral"

    pos = 0
    for m in _TAG_RE.finditer(text):
        chunk = text[pos:m.start()].strip()
        if chunk:
            clean_parts.append(chunk)
            segments.append(
                SpeechSegment(
                    text=chunk,
                    emotion=current_emo,
                    register=current_reg,
                    pause_after=_estimate_pause(chunk),
                )
            )
        current_reg, current_emo = normalize_emotion_tag(m.group(1), m.group(2))
        pos = m.end()

    tail = text[pos:].strip()
    if tail:
        clean_parts.append(tail)
        segments.append(
            SpeechSegment(
                text=tail,
                emotion=current_emo,
                register=current_reg,
                pause_after=_estimate_pause(tail),
            )
        )

    clean_display = " ".join(clean_parts).strip()
    # If no tags were present, split into natural sentences for incremental TTS
    if len(segments) <= 1 and clean_display:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_display) if s.strip()]
        if len(sentences) > 1:
            segments = [
                SpeechSegment(
                    text=s,
                    emotion=current_emo,
                    register=current_reg,
                    pause_after=_estimate_pause(s),
                )
                for s in sentences
            ]

    return clean_display, segments


def _estimate_pause(sentence: str) -> float:
    s = (sentence or "").strip()
    if s.endswith("?"):
        return 0.38
    if s.endswith("!") or s.endswith("..."):
        return 0.35
    if len(s) > 90:
        return 0.32
    return 0.24


class SurfaceLayer:
    """
    Tier 1 — Fast conversational reflex & intent classifier.
    Identifies unfinished speech, non-addressed utterances, and whether a
    short immediate acknowledgement is helpful in voice mode without duplicating
    the Deep Layer's answer.
    """

    def evaluate(
        self,
        user_input: str,
        voice_mode: bool = False,
        llm_client=None,
        use_llm_reflex: bool = False,
        interrupted_context: str = "",
    ) -> SurfaceDecision:
        text = (user_input or "").strip()
        if not text:
            return SurfaceDecision(status="not_for_me", intent="general", mode="think")

        low = text.lower()
        words = text.split()

        # Detect unfinished trailing fragments in voice mode
        if voice_mode and len(words) <= 4 and _UNFINISHED_RE.search(text):
            return SurfaceDecision(
                status="unfinished",
                intent="unfinished",
                mode="think",
            )

        # Classify intent heuristically first (0ms latency)
        if interrupted_context:
            intent = "continuation"
        elif any(low.startswith(g) for g in ("hi", "hello", "hey", "good morning", "good evening", "yo")) and len(words) <= 5:
            intent = "greeting"
        elif "?" in text or low.startswith(("what", "why", "how", "when", "where", "who", "do you", "can you", "should")):
            intent = "question"
        elif any(w in low for w in ("feel", "stressed", "worried", "excited", "happy", "sad", "tired", "overwhelmed")):
            intent = "emotional"
        elif any(w in low for w in ("think", "opinion", "agree", "disagree", "believe", "perspective")):
            intent = "opinion"
        else:
            intent = "general"

        # Optional LLM reflex for voice mode when a natural short acknowledgement helps bridge latency
        if voice_mode and use_llm_reflex and llm_client is not None and len(words) >= 8 and not interrupted_context:
            try:
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are Luna's fast surface reflex. Return strict JSON only: "
                            '{"status":"ok|unfinished|not_for_me","mode":"say+think|think","acknowledgement":"short <=6 word natural reaction or empty","emotion":"curious|warm|amused|thoughtful|neutral"}. '
                            "Only provide an acknowledgement if the user shared something substantial; NEVER answer the question."
                        ),
                    },
                    {"role": "user", "content": text},
                ]
                raw = llm_client.generate_response(messages, user_input=text, role="factual")
                m = re.search(r"\{.*\}", raw or "", re.DOTALL)
                if m:
                    data = json.loads(m.group(0))
                    ack = (data.get("acknowledgement") or "").strip()
                    status = data.get("status", "ok")
                    if status not in ("ok", "unfinished", "not_for_me"):
                        status = "ok"
                    mode = data.get("mode", "think")
                    if mode not in ("say+think", "think") or not ack:
                        mode = "think"
                        ack = ""
                    # Guard against full-answer leakage in surface
                    if len(ack.split()) > 10:
                        ack = ""
                        mode = "think"
                    return SurfaceDecision(
                        status=status,
                        intent=intent,
                        mode=mode,
                        acknowledgement=ack,
                        emotion=data.get("emotion", "curious"),
                        register="casual",
                    )
            except Exception:
                pass

        # Fast deterministic voice-mode acknowledgement for longer turns
        if voice_mode and len(words) >= 14 and not interrupted_context:
            ack_map = {
                "question": ("Hmm, let me think about that.", "thoughtful"),
                "emotional": ("I hear you.", "caring"),
                "opinion": ("Wait, let's look at that.", "curious"),
                "general": ("Oh, that's interesting.", "curious"),
            }
            ack, emo = ack_map.get(intent, ("", "neutral"))
            if ack:
                return SurfaceDecision(
                    status="ok",
                    intent=intent,
                    mode="say+think",
                    acknowledgement=ack,
                    emotion=emo,
                    register="casual",
                )

        return SurfaceDecision(status="ok", intent=intent, mode="think")


class DeepLayer:
    """
    Tier 2 — Main Companion Conversation Engine.
    Combines Core Identity, DynamicState, EvolutionEngine calibration,
    PatternInterpreter insights, retrieved memories, and interruption context.
    """

    @staticmethod
    def build_messages(
        core_identity: str,
        behavioral_directives: str,
        history: List[Dict[str, str]],
        user_input: str,
        memories_block: str = "",
        location_context: str = "",
        profile_summary: str = "",
        voice_mode: bool = False,
        surface_blurt: str = "",
        interrupted_speech: str = "",
        ambiguous_reference: bool = False,
        correction_mode: bool = False,
    ) -> List[Dict[str, str]]:
        from datetime import datetime as _dt
        today_str = _dt.now().strftime("%A, %B %d, %Y (%Y-%m-%d)")
        sections: List[str] = [
            core_identity.strip(),
            behavioral_directives.strip(),
            f"Current Date & Time: {today_str}.",
            (
                "Companion Conversational Principles:\n"
                "- Be natural, observant, warm without over-enthusiasm, and authentic.\n"
                "- Let personality shape your tone and phrasing—never use it as an excuse to add unrelated content.\n"
                "- Never use generic customer-service phrasing.\n"
                "- You may optionally prefix sentences with a normalized emotion tag like "
                "[casual:curious], [warm:caring], [serious:skeptical], or [casual:amused] "
                "to guide voice delivery, or write plain natural prose."
            ),
            (
                "Response Discipline & Context Rules:\n"
                "- Answer what was actually asked; let the user's latest message set the scope.\n"
                "- Match length to complexity: give direct answers to simple factual questions, and thorough depth to technical or complex ones.\n"
                "- Stop once the question is answered. Do not end every reply with a follow-up question or forced reflection.\n"
                "- Never force metaphors, analogies, or connections to the user's profession, projects, or personal background.\n"
                "- Never describe your internal reasoning, response structure, or why you phrased something a certain way unless asked.\n"
                "- Never invent or output fake tool syntax (such as `[tool: ...]` or placeholder `example.com` URLs). If you do not have live web/image results in this turn, say so plainly.\n"
                "- Apply remembered preferences silently without announcing that you remember them."
            ),
        ]

        if voice_mode:
            sections.append(
                "Voice Delivery Note (CRITICAL — Speak like a real human companion, NOT an AI):\n"
                "- Talk aloud in 1-4 natural, unscripted-sounding sentences.\n"
                "- Use contractions (I'm, don't, that's, you're), natural reactions ('Wait—', 'Honestly,', 'Oh, nice.', 'Hmm...'), "
                "and varied sentence rhythm with dashes or ellipses for natural breath pauses.\n"
                "- NEVER use stiff AI filler ('How can I help?', 'That's a great question', 'I understand', 'Let me know if you need anything').\n"
                "- Shift emotions naturally across sentences with tags like [casual:curious], [casual:amused], [warm:caring], [serious:skeptical].\n"
                "- Avoid markdown bullet lists, URLs, or code blocks."
            )
        else:
            sections.append(
                "Text Delivery Note:\n"
                "- You are in text chat (voice off); match response length to the question—brief for simple queries, detailed when technical depth is needed."
            )

        if location_context:
            sections.append(location_context)
        if profile_summary:
            sections.append(profile_summary)
        if memories_block:
            sections.append(memories_block)
        if surface_blurt:
            sections.append(
                f"Immediate Acknowledgement Already Spoken Aloud:\n"
                f"You just said: \"{surface_blurt}\"\n"
                "Continue directly from there without repeating or paraphrasing that acknowledgement."
            )
        if interrupted_speech:
            sections.append(
                f"Interruption Context:\n"
                f"You were mid-response saying: \"...{interrupted_speech}\" when the user interrupted you.\n"
                "Acknowledge or pivot naturally to what the user just said without restarting your old answer."
            )
        if ambiguous_reference:
            sections.append(
                "Ambiguity Note:\n"
                "The user's message contains an unresolved reference (such as 'these', 'those', or 'that') "
                "with no prior context in this conversation. Ask a brief, direct clarifying question instead of guessing."
            )
        if correction_mode:
            sections.append(
                "Correction Handling:\n"
                "The user is pointing out an irrelevant or off-topic part of your previous reply. "
                "Briefly and directly acknowledge the mistake without defending it, lecturing, or explaining internal layers, "
                "and give the straightforward answer or clarification."
            )

        system_prompt = "\n\n".join(s for s in sections if s)
        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        messages.extend(history[-10:])
        messages.append({"role": "user", "content": user_input})
        return messages


class ReflectionLayer:
    """
    Tier 3 — Asynchronous background reflection and memory/evolution evaluator.
    Never blocks active conversation and never exposes internal chain-of-thought.
    """

    def schedule(
        self,
        llm_client,
        user_input: str,
        assistant_response: str,
        dynamic_state_mgr,
        evolution_engine,
        evolution_state: Dict[str, Any],
        memory_store=None,
        session_id: Optional[str] = None,
        on_complete: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> threading.Thread:
        t = threading.Thread(
            target=self._run,
            args=(
                llm_client,
                user_input,
                assistant_response,
                dynamic_state_mgr,
                evolution_engine,
                evolution_state,
                memory_store,
                session_id,
                on_complete,
            ),
            daemon=True,
        )
        t.start()
        return t

    def _run(
        self,
        llm_client,
        user_input: str,
        assistant_response: str,
        dynamic_state_mgr,
        evolution_engine,
        evolution_state: Dict[str, Any],
        memory_store,
        session_id: Optional[str],
        on_complete: Optional[Callable[[Dict[str, Any]], None]],
    ) -> None:
        result = self.reflect_sync(
            llm_client=llm_client,
            user_input=user_input,
            assistant_response=assistant_response,
            dynamic_state_mgr=dynamic_state_mgr,
            memory_store=memory_store,
            session_id=session_id,
        )
        if on_complete and result:
            try:
                on_complete(result)
            except Exception:
                pass

    def reflect_sync(
        self,
        llm_client,
        user_input: str,
        assistant_response: str,
        dynamic_state_mgr=None,
        memory_store=None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run structured reflection synchronously (useful for tests & background thread)."""
        text = (user_input or "").strip()
        resp = (assistant_response or "").strip()
        if not text or not resp:
            return {}

        reflection: Dict[str, Any] = {}
        # Heuristic baseline for short trivial turns to avoid unnecessary LLM calls
        if len(text.split()) >= 5 and llm_client is not None:
            try:
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are Luna's background reflection evaluator. Output strict JSON only, no prose: "
                            '{"active_topic":"short topic or empty",'
                            '"pending_follow_up":"natural follow-up question/topic for later or empty",'
                            '"observation":"concise 1-sentence behavioural observation or empty",'
                            '"mood_hint":"calm|curious|amused|warm|focused|playful|concerned|skeptical",'
                            '"evidence_quote":"verbatim user quote worth remembering or empty",'
                            '"insight_acknowledged":false,'
                            '"user_resistance":0.2}. '
                            "Never invent facts. Keep observations grounded in the turn."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"User: {text}\nLuna: {resp}",
                    },
                ]
                raw = llm_client.generate_response(messages, user_input=text, role="factual")
                m = re.search(r"\{.*\}", raw or "", re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, dict):
                        reflection = parsed
            except Exception:
                reflection = {}

        if dynamic_state_mgr is not None and reflection:
            dynamic_state_mgr.apply_reflection(reflection)

        # Store verbatim evidence if memory_store supports add_memory_evidence
        quote = (reflection.get("evidence_quote") or "").strip()
        if quote and memory_store is not None and hasattr(memory_store, "add_memory_evidence"):
            try:
                memory_store.add_memory_evidence(
                    session_id=session_id or "",
                    user_quote=quote,
                    topic=reflection.get("active_topic", ""),
                    observation=reflection.get("observation", ""),
                    confidence=0.85,
                )
            except Exception:
                pass

        return reflection
