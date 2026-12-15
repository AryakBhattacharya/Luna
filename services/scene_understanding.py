"""Structured Scene Understanding and Spatial Prompt Construction (Part 14)."""

from dataclasses import dataclass, field
import json
import re


_WORD_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "single": 1,
    "two": 2,
    "pair": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
}

_SPATIAL_CUES = [
    ("standing on top of", "standing_on_top_of"),
    ("balancing on top of", "balancing_on_top_of"),
    ("balancing on", "balancing_on_top_of"),
    ("standing on", "standing_on_top_of"),
    ("sitting inside", "sitting_inside"),
    ("inside", "inside"),
    ("leaning against", "leaning_against"),
    ("walking across", "walking_across"),
    ("floating on", "floating_on"),
    ("standing beside", "standing_beside"),
    ("beside", "beside"),
    ("behind", "behind"),
    ("touching", "touching"),
    ("on top of", "on_top_of"),
]


@dataclass
class EntityCount:
    entity: str
    count: int = 1

    def to_dict(self) -> dict:
        return {"entity": self.entity, "count": self.count}


@dataclass
class SpatialRelationship:
    subject: str
    relationship: str
    obj: str

    def to_dict(self) -> dict:
        return {
            "subject": self.subject,
            "relationship": self.relationship,
            "object": self.obj,
        }


@dataclass
class ScenePlan:
    subject: EntityCount
    action: str = ""
    objects: list[EntityCount] = field(default_factory=list)
    spatial_relationships: list[SpatialRelationship] = field(default_factory=list)
    environment: str = ""
    composition: str = "single_coherent_scene"
    additional_subjects: bool = False
    additional_unrequested_objects: bool = False

    def to_dict(self) -> dict:
        return {
            "subject": self.subject.to_dict(),
            "action": self.action,
            "objects": [o.to_dict() for o in self.objects],
            "spatial_relationships": [r.to_dict() for r in self.spatial_relationships],
            "environment": self.environment,
            "composition": self.composition,
            "additional_subjects": self.additional_subjects,
            "additional_unrequested_objects": self.additional_unrequested_objects,
        }


def _strip_command_and_style_prefix(text: str) -> str:
    cleaned = " ".join((text or "").strip().split())
    cleaned = re.sub(
        r"^(?:please\s+)?(?:create|generate|make|draw|render|produce|paint|show me)\s+"
        r"(?:an?\s+)?(?:single\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:photorealistic|realistic|anime|cinematic|watercolor|oil\s+painting|3d\s+render(?:ed)?)\s+"
        r"(?:photograph|photo|image|picture|illustration|painting|scene|artwork)\s+of\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(?:photograph|photo|image|picture|illustration|painting|scene|artwork)\s+of\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip(" .")


def _extract_count_and_entity(phrase: str) -> EntityCount:
    p = re.sub(r"^(?:(?:a|an)\s+)?single\s+", "", phrase.strip(), flags=re.IGNORECASE)
    m = re.match(r"^(\d+|a|an|one|single|two|three|four|five|six)\s+(.+)$", p, re.IGNORECASE)
    if m:
        raw_num = m.group(1).lower()
        cnt = int(raw_num) if raw_num.isdigit() else _WORD_NUMBERS.get(raw_num, 1)
        ent = m.group(2).strip()
        return EntityCount(entity=ent, count=cnt)
    return EntityCount(entity=p, count=1)


def extract_scene_plan_deterministic(user_prompt: str) -> ScenePlan:
    """Fast, zero-network deterministic ScenePlan extractor."""
    raw = (user_prompt or "").strip()
    low = raw.lower()
    core = _strip_command_and_style_prefix(raw)

    # Check if user explicitly asked for a collage / sheet / grid
    multi_comp = any(
        k in low
        for k in ("character sheet", "turnaround", "collage", "grid", "multiple panels", "storyboard")
    )
    composition = "multi_panel_sheet" if multi_comp else "single_coherent_scene"

    # Find primary spatial relationship
    matched_cue = ""
    matched_rel = ""
    for cue, rel_name in _SPATIAL_CUES:
        if f" {cue} " in f" {core.lower()} ":
            matched_cue = cue
            matched_rel = rel_name
            break

    if matched_cue:
        parts = re.split(rf"\b{re.escape(matched_cue)}\b", core, maxsplit=1, flags=re.IGNORECASE)
        left = parts[0].strip(" ,.")
        right = parts[1].strip(" ,.") if len(parts) > 1 else ""
        subj = _extract_count_and_entity(left)

        # Split trailing environment cues like "during a storm", "floating on a lake", "in a modern living room"
        env = ""
        obj_phrase = right
        m_env = re.search(r"\b(?:during|in|at|floating on)\s+(?:a|an|the)?\s*([^,]+)$", right, flags=re.IGNORECASE)
        if m_env and m_env.start() > 2:
            env = m_env.group(0).strip()
            obj_phrase = right[: m_env.start()].strip(" ,.")

        obj_ec = _extract_count_and_entity(obj_phrase) if obj_phrase else None
        objs = [obj_ec] if obj_ec and obj_ec.entity else []
        rels = (
            [SpatialRelationship(subject=subj.entity, relationship=matched_rel, obj=obj_ec.entity)]
            if obj_ec and obj_ec.entity
            else []
        )
        return ScenePlan(
            subject=subj,
            action=matched_rel.replace("_", " "),
            objects=objs,
            spatial_relationships=rels,
            environment=env,
            composition=composition,
            additional_subjects=(subj.count > 1),
            additional_unrequested_objects=False,
        )

    subj = _extract_count_and_entity(core or raw)
    return ScenePlan(
        subject=subj,
        action="",
        objects=[],
        spatial_relationships=[],
        environment="",
        composition=composition,
        additional_subjects=(subj.count > 1),
        additional_unrequested_objects=False,
    )


def extract_scene_plan(user_prompt: str, llm_client=None) -> ScenePlan:
    """
    Extract structured ScenePlan. Uses LLM when provided and reachable,
    falling back to deterministic extraction without failing.
    """
    det = extract_scene_plan_deterministic(user_prompt)
    if llm_client is None:
        return det

    sys_msg = (
        "Extract a strict JSON ScenePlan from the user's image prompt. "
        "Do NOT invent unrequested subjects, objects, or environments. "
        "Return ONLY JSON with keys: "
        '{"subject":{"entity":"...","count":1},"action":"...",'
        '"objects":[{"entity":"...","count":1}],'
        '"spatial_relationships":[{"subject":"...","relationship":"...","object":"..."}],'
        '"environment":"...","composition":"single_coherent_scene",'
        '"additional_subjects":false,"additional_unrequested_objects":false}.'
    )
    try:
        prov, mod, _, _ = llm_client._get_route(role="tool")
        msg = llm_client.call_model(
            prov,
            mod,
            [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_prompt}],
        )
        raw = getattr(msg, "content", "") or ""
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return det
        data = json.loads(m.group(0))
        s_data = data.get("subject") or {}
        subj = EntityCount(
            entity=str(s_data.get("entity") or det.subject.entity).strip(),
            count=max(1, int(s_data.get("count") or det.subject.count)),
        )
        objs = [
            EntityCount(entity=str(o.get("entity", "")).strip(), count=max(1, int(o.get("count") or 1)))
            for o in (data.get("objects") or [])
            if isinstance(o, dict) and o.get("entity")
        ]
        rels = [
            SpatialRelationship(
                subject=str(r.get("subject", subj.entity)).strip(),
                relationship=str(r.get("relationship", "")).strip(),
                obj=str(r.get("object", "")).strip(),
            )
            for r in (data.get("spatial_relationships") or [])
            if isinstance(r, dict) and r.get("relationship") and r.get("object")
        ]
        return ScenePlan(
            subject=subj,
            action=str(data.get("action") or det.action).strip(),
            objects=objs or det.objects,
            spatial_relationships=rels or det.spatial_relationships,
            environment=str(data.get("environment") or det.environment).strip(),
            composition=str(data.get("composition") or det.composition).strip(),
            additional_subjects=bool(data.get("additional_subjects", subj.count > 1)),
            additional_unrequested_objects=bool(data.get("additional_unrequested_objects", False)),
        )
    except Exception:
        return det


def _count_phrase(ec: EntityCount) -> str:
    if ec.count == 1:
        return f"one single {ec.entity}"
    return f"exactly {ec.count} {ec.entity}"


def render_spatial_scene_prompt(plan: ScenePlan, raw_prompt: str) -> str:
    """
    Translate a ScenePlan into a front-loaded, spatially explicit, natural prompt
    for diffusion/CLIP encoders without appending raw JSON keys.
    """
    if not plan.spatial_relationships:
        core = _strip_command_and_style_prefix(raw_prompt)
        if plan.subject.count == 1 and not core.lower().startswith(("one ", "a ", "an ", "single ")):
            core = f"one single {core}"
        if plan.composition == "single_coherent_scene":
            return f"{core}, one unified scene"
        return core

    rel = plan.spatial_relationships[0]
    subj_txt = _count_phrase(plan.subject)
    obj_ec = plan.objects[0] if plan.objects else EntityCount(entity=rel.obj, count=1)
    obj_txt = _count_phrase(obj_ec)

    rel_key = rel.relationship.lower().replace(" ", "_")
    if rel_key in ("standing_on_top_of", "balancing_on_top_of", "on_top_of"):
        spatial_sentence = (
            f"{subj_txt} physically balancing on top of {obj_txt}, "
            f"its feet positioned squarely on the upper surface of the {obj_ec.entity} supporting its full weight"
        )
    elif rel_key in ("sitting_inside", "inside"):
        spatial_sentence = f"{subj_txt} sitting inside {obj_txt}, clearly positioned within the {obj_ec.entity}"
    elif rel_key == "leaning_against":
        spatial_sentence = f"{subj_txt} leaning directly against {obj_txt}"
    elif rel_key == "walking_across":
        spatial_sentence = f"{subj_txt} walking across {obj_txt}"
    elif rel_key == "floating_on":
        spatial_sentence = f"{subj_txt} floating on {obj_txt}"
    else:
        spatial_sentence = f"{subj_txt} {rel.relationship.replace('_', ' ')} {obj_txt}"

    parts = [spatial_sentence]
    if plan.environment:
        parts.append(plan.environment)
    if plan.composition == "single_coherent_scene":
        parts.append("one unified coherent scene")
    return ", ".join(p for p in parts if p)


def build_composition_negatives(plan: ScenePlan) -> str:
    """Negative prompt guards preventing character sheets, collages, and extra subjects."""
    if plan.composition != "single_coherent_scene":
        return ""
    guards = [
        "character sheet",
        "character turnaround",
        "multiple views",
        "reference sheet",
        "concept art sheet",
        "collage",
        "split screen",
        "multi-panel",
        "grid",
        "multiple poses",
    ]
    if plan.subject.count == 1:
        guards.append(f"multiple {plan.subject.entity}s")
        guards.append("duplicate subject")
    return ", ".join(guards)
