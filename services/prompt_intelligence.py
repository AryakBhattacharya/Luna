"""Prompt intelligence pipeline: style classification, Direct/Enhanced/Creative modes, and model compatibility."""

from dataclasses import dataclass, field
import re

from services.model_registry import ModelCapability, is_explicit_request, select_best_model
from services.scene_understanding import (
    ScenePlan,
    build_composition_negatives,
    extract_scene_plan,
    render_spatial_scene_prompt,
)
from services.style_system import (
    CREATIVE_TEMPLATES,
    StylePreset,
    get_style_preset,
)

PROMPT_MODES = ("Direct", "Enhanced", "Creative")
REFERENCE_PURPOSES = ("character", "environment", "style", "composition", "object")


@dataclass
class ReferenceImageSpec:
    path: str
    purpose: str = "character"  # character | environment | style | composition | object

    def to_dict(self) -> dict:
        return {"path": self.path, "purpose": self.purpose}

    @classmethod
    def from_dict(cls, data: dict) -> "ReferenceImageSpec":
        return cls(
            path=str(data.get("path", "")).strip(),
            purpose=str(data.get("purpose", "character")).strip().lower() or "character",
        )


@dataclass
class ProcessedMediaRequest:
    original_prompt: str
    processed_prompt: str
    negative_prompt: str
    prompt_mode: str
    requested_style_id: str
    applied_style: StylePreset
    creative_template_id: str
    selected_model: ModelCapability | None
    compatibility_warning: str = ""
    references: list[ReferenceImageSpec] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    scene_plan: ScenePlan | None = None


_IMAGE_STYLE_CUES: list[tuple[tuple[str, ...], str]] = [
    (("anime", "manga", "cel shaded", "cel-shaded"), "anime"),
    (("photorealistic", "photograph", "photo of", "realistic", "candid photo", "dslr", "real life", "live action", "live-action", "real person", "real-life"), "photorealistic"),
    (("cinematic", "film still", "anamorphic", "35mm"), "cinematic"),
    (("watercolor", "aquarelle"), "watercolor"),
    (("oil painting", "impasto", "canvas painting"), "oil_painting"),
    (("3d render", "cgi", "octane", "blender", "pixar", "3d style"), "3d_render"),
    (("digital art", "concept art", "digital painting", "cyberpunk", "sci-fi"), "digital_art"),
    (("illustration", "illustrated", "storybook", "sketch", "pencil", "line art"), "illustration"),
    (("vintage", "retro photo", "kodachrome", "polaroid", "1970s", "1980s"), "vintage_photography"),
    (("minimalist", "minimalism"), "minimalist"),
    (("documentary", "photojournalism", "reportage"), "documentary_photography"),
    (("architectural", "architecture", "interior design"), "architectural_visualization"),
    (("surreal", "surrealism", "dreamlike"), "surrealism"),
    (("fantasy", "mythical", "dark fantasy"), "fantasy"),
]

_VIDEO_STYLE_CUES: list[tuple[tuple[str, ...], str]] = [
    (("photorealistic", "realistic", "live action", "live-action"), "Photorealistic Cinematic"),
    (("watercolor",), "Watercolor Storybook"),
    (("storybook", "nursery rhyme"), "Animated Storybook"),
    (("dark fantasy", "gothic"), "Dark Fantasy Animation"),
    (("documentary",), "Documentary"),
    (("historical",), "Stylized Historical Animation"),
    (("3d feature", "pixar"), "Stylized 3D Feature"),
    (("3d", "animation", "animated"), "Cinematic 3D Animation"),
]


def classify_visual_style(
    user_prompt: str,
    explicit_style: str = "",
    media_type: str = "image",
) -> tuple[str, str]:
    """
    Determine (requested_style_id, source) where explicit user prompt cues
    override default fallbacks, and explicit UI selection takes priority
    unless the prompt explicitly specifies a conflicting style.
    """
    low = (user_prompt or "").lower()
    cues = _VIDEO_STYLE_CUES if media_type == "video" else _IMAGE_STYLE_CUES
    detected = ""
    for keywords, style_id in cues:
        if any(k in low for k in keywords):
            detected = style_id
            break

    if detected:
        return detected, "prompt"
    if explicit_style:
        return explicit_style, "ui"
    return ("Cinematic 3D Animation" if media_type == "video" else "photorealistic"), "default"


def extract_entities(user_prompt: str) -> list[str]:
    """Lightweight noun/subject phrase extraction without inventing anything."""
    cleaned = re.sub(
        r"^(create|generate|make|draw|render|produce|show me|give me)\s+(an?\s+)?",
        "",
        (user_prompt or "").strip(),
        flags=re.IGNORECASE,
    )
    parts = [p.strip() for p in re.split(r"[,;]+|\band\b|\bwith\b|\bin\b|\bon\b", cleaned) if p.strip()]
    return parts[:8]


def _apply_prompt_mode(
    clean_prompt: str,
    style: StylePreset,
    mode: str,
    media_type: str,
    template_id: str,
    references: list[ReferenceImageSpec],
) -> str:
    """
    Construct the final positive prompt according to Direct / Enhanced / Creative mode.
    Never modifies `clean_prompt` in-place or injects anime terms for non-anime styles.
    """
    for_video = media_type == "video"
    ref_notes = []
    for ref in references:
        if ref.purpose == "character":
            ref_notes.append("preserve reference character likeness and proportions")
        elif ref.purpose == "environment":
            ref_notes.append("match reference environment and spatial layout")
        elif ref.purpose == "style":
            ref_notes.append("follow reference visual style and palette")
        elif ref.purpose == "composition":
            ref_notes.append("follow reference framing and composition")
        elif ref.purpose == "object":
            ref_notes.append("preserve reference object design and material details")

    tpl = CREATIVE_TEMPLATES.get(template_id or "none")
    tpl_frag = tpl.layout_guidance if tpl and tpl.layout_guidance else ""

    if mode == "Direct":
        # Minimal, faithful: keep exact user subject + concise style medium & lighting only.
        segments = [clean_prompt]
        if style.positive_prompt:
            segments.append(style.positive_prompt)
        if tpl_frag:
            segments.append(tpl_frag)
        if for_video and style.motion_guidance:
            segments.append(style.motion_guidance)
        if ref_notes:
            segments.extend(ref_notes)
        return ", ".join(s for s in segments if s)

    if mode == "Enhanced":
        # Expand clarity, lighting, texture, composition without adding new subjects/settings.
        segments = [
            clean_prompt,
            style.build_positive_fragment(for_video=for_video),
            "clear spatial relationships, sharp subject focus, physically coherent details",
        ]
        if tpl_frag:
            segments.append(tpl_frag)
        if ref_notes:
            segments.extend(ref_notes)
        return ", ".join(s for s in segments if s)

    # Creative mode: allows richer atmosphere, environment, and dramatic staging.
    segments = [
        clean_prompt,
        style.build_positive_fragment(for_video=for_video),
        "richly detailed atmospheric background, expressive environmental depth, evocative staging",
    ]
    if tpl_frag:
        segments.append(tpl_frag)
    if ref_notes:
        segments.extend(ref_notes)
    return ", ".join(s for s in segments if s)


def process_media_request(
    user_prompt: str,
    *,
    media_type: str = "image",
    explicit_style: str = "",
    prompt_mode: str = "Direct",
    creative_template_id: str = "none",
    user_negative_prompt: str = "",
    installed_models: list[tuple[str, str]] | None = None,
    explicit_model: str = "",
    references: list[ReferenceImageSpec] | None = None,
    llm_client=None,
) -> ProcessedMediaRequest:
    """Execute the full Luna prompt intelligence & model compatibility pipeline."""
    raw = (user_prompt or "").strip()
    mode = prompt_mode if prompt_mode in PROMPT_MODES else "Direct"
    refs = list(references or [])
    entities = extract_entities(raw)

    style_key, _source = classify_visual_style(raw, explicit_style=explicit_style, media_type=media_type)
    style = get_style_preset(style_key, media_type=media_type)

    scene_plan = extract_scene_plan(raw, llm_client=llm_client) if media_type == "image" else None
    scene_prompt = render_spatial_scene_prompt(scene_plan, raw) if scene_plan else raw

    processed = _apply_prompt_mode(
        scene_prompt,
        style=style,
        mode=mode,
        media_type=media_type,
        template_id=creative_template_id,
        references=refs,
    )

    neg_parts = []
    if style.negative_prompt:
        neg_parts.append(style.negative_prompt)
    if scene_plan:
        comp_neg = build_composition_negatives(scene_plan)
        if comp_neg:
            neg_parts.append(comp_neg)
    if (user_negative_prompt or "").strip():
        neg_parts.append(user_negative_prompt.strip())
    final_negative = ", ".join(neg_parts)

    explicit_req = is_explicit_request(user_prompt)
    selected_cap, warning = select_best_model(
        installed_models or [],
        style=style,
        explicit_model=explicit_model,
        has_references=bool(references),
        is_explicit=explicit_req,
    )
    if selected_cap and not selected_cap.supports_negative_prompt:
        final_negative = ""
    if selected_cap and "kontext" in selected_cap.model_id.lower() and references:
        # Kontext expects a direct natural-language edit instruction, not spatial T2I boilerplate
        low_raw = raw.lower().strip()
        if low_raw in ("make this realistic", "make it realistic", "make this photorealistic", "realistic"):
            processed = (
                "Convert this image into a realistic live-action photograph with natural lighting, "
                "authentic real-world textures, realistic skin, hair, and materials while preserving "
                "the exact subjects, pose, and composition."
            )
        else:
            processed = raw
    if selected_cap and any(k in selected_cap.model_id.lower() for k in ("pony", "autismmix", "hassaku", "babesbystableyogi")):
        if "score_9" not in processed.lower():
            processed = f"score_9, score_8_up, score_7_up, {processed}"

    return ProcessedMediaRequest(
        original_prompt=raw,
        processed_prompt=processed,
        negative_prompt=final_negative,
        prompt_mode=mode,
        requested_style_id=style.id,
        applied_style=style,
        creative_template_id=creative_template_id or "none",
        selected_model=selected_cap,
        compatibility_warning=warning,
        references=refs,
        entities=entities,
        scene_plan=scene_plan,
    )
