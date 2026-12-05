import json
import re


_SIGNAL_RE = re.compile(
    r"\b(my name is|i am |i'm |i work |my job|my role|i prefer|i like|i love|i hate|"
    r"i live in|my timezone|my goal|working on|my project|call me|always |never )\b",
    re.IGNORECASE,
)


def should_extract_facts(user_input: str) -> bool:
    """Quick heuristic check to avoid unnecessary LLM calls on trivial turns."""
    if not user_input or len(user_input.strip()) < 10:
        return False
    return bool(_SIGNAL_RE.search(user_input))


def extract_profile_facts(llm_client, memory_store, user_input: str, assistant_response: str = "") -> list:
    """
    Extract stable user facts, preferences, projects, or habits from a turn
    and upsert them into MemoryStore (deduplicating by normalized key).
    Returns a list of extracted {"key", "value", "category"} dicts.
    """
    if llm_client is None or memory_store is None or not should_extract_facts(user_input):
        return []

    existing = memory_store.get_all_facts()
    existing_keys = ", ".join(sorted(existing.keys())[:30]) if existing else "(none)"

    messages = [
        {
            "role": "system",
            "content": (
                "Extract ONLY stable, long-term facts about the user (name, occupation, "
                "preferences, ongoing projects, habits, timezone, goals) from the message. "
                "Reuse existing keys when updating an existing fact. "
                f"Existing keys: {existing_keys}. "
                'Return strict JSON array of objects: [{"key": "snake_case_key", "value": "concise value", "category": "preference|project|identity|habit"}]. '
                "Return [] if there are no durable facts."
            ),
        },
        {
            "role": "user",
            "content": f"User said: {user_input}\nAssistant replied: {assistant_response}",
        },
    ]

    try:
        raw = llm_client.generate_response(messages, user_input=user_input, role="factual")
        match = re.search(r"\[.*\]", raw or "", re.DOTALL)
        if not match:
            return []
        items = json.loads(match.group(0))
        if not isinstance(items, list):
            return []

        saved = []
        for item in items[:5]:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key", "")).strip().lower().replace(" ", "_")
            val = str(item.get("value", "")).strip()
            cat = str(item.get("category", "general")).strip().lower()
            if key and val and len(key) <= 48 and len(val) <= 200:
                memory_store.set_fact(key, val, category=cat, source="auto")
                saved.append({"key": key, "value": val, "category": cat})
        return saved
    except Exception:
        return []
