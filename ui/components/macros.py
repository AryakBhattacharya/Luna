from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, List

from PyQt6.QtCore import QSettings
from PyQt6.QtGui import QKeySequence


@dataclass
class MacroDefinition:
    action_id: str
    label: str
    shortcut: str
    enabled: bool = True


DEFAULT_MACROS: List[MacroDefinition] = [
    MacroDefinition("start_voice_chat", "Start Voice Chat", "Ctrl+Shift+V", True),
    MacroDefinition("return_to_text_chat", "Return to Text Chat", "Ctrl+Shift+T", True),
    MacroDefinition("toggle_voice_playback", "Toggle Voice Playback", "Ctrl+Shift+M", True),
    MacroDefinition("toggle_listening", "Toggle Listening", "Ctrl+Shift+L", True),
    MacroDefinition("switch_conversation_mode", "Switch Conversation Mode", "", False),
    MacroDefinition("switch_model", "Switch Between Models", "Ctrl+Shift+O", True),
    MacroDefinition("start_temporary_chat", "Start Temporary Chat", "Ctrl+Shift+P", True),
    MacroDefinition("start_new_chat", "Start New Conversation", "", False),
    MacroDefinition("open_settings", "Open Settings", "", False),
    MacroDefinition("toggle_captions", "Toggle Captions", "Ctrl+Shift+C", True),
    MacroDefinition("toggle_wake_word", "Toggle Wake Word Detection", "Ctrl+Shift+W", True),
]


def normalize_shortcut(seq: str) -> str:
    s = (seq or "").strip()
    if not s:
        return ""
    return QKeySequence(s).toString(QKeySequence.SequenceFormat.PortableText)


def load_macros() -> List[MacroDefinition]:
    store = QSettings("Luna", "Macros")
    raw = store.value("macros_v1", "", type=str) or ""
    saved: Dict[str, dict] = {}
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("action_id"):
                        saved[item["action_id"]] = item
        except Exception:
            pass

    out: List[MacroDefinition] = []
    for d in DEFAULT_MACROS:
        ov = saved.get(d.action_id)
        if ov is not None:
            out.append(
                MacroDefinition(
                    action_id=d.action_id,
                    label=d.label,
                    shortcut=normalize_shortcut(str(ov.get("shortcut", d.shortcut))),
                    enabled=bool(ov.get("enabled", d.enabled)),
                )
            )
        else:
            out.append(MacroDefinition(d.action_id, d.label, d.shortcut, d.enabled))
    return out


def save_macros(macros: List[MacroDefinition]) -> None:
    store = QSettings("Luna", "Macros")
    payload = [
        {
            "action_id": m.action_id,
            "shortcut": normalize_shortcut(m.shortcut),
            "enabled": bool(m.enabled),
        }
        for m in macros
    ]
    store.setValue("macros_v1", json.dumps(payload))


def find_shortcut_conflict(
    macros: List[MacroDefinition],
    action_id: str,
    candidate_shortcut: str,
) -> str | None:
    """Return the conflicting macro label if another enabled macro uses the same shortcut."""
    norm = normalize_shortcut(candidate_shortcut)
    if not norm:
        return None
    for m in macros:
        if m.action_id != action_id and m.enabled and normalize_shortcut(m.shortcut) == norm:
            return m.label
    return None
