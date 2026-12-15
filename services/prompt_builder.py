"""Centralized Visual Style, Visual Bible, and Prompt Construction system for Luna Video Studio."""

from dataclasses import dataclass, field

from services.style_system import VIDEO_STYLES, get_style_preset

VISUAL_STYLE_PRESETS = {
    name: preset.build_positive_fragment(for_video=True)
    for name, preset in VIDEO_STYLES.items()
}

DEFAULT_HISTORICAL_NEGATIVE = (
    "modern clothing, modern buildings, tower bridge, steel suspension cables, neon signs, "
    "photorealistic stock footage, inconsistent character face, deformed hands, extra limbs, "
    "text, watermark, logo, blurry, low quality, flickering, static frame"
)

CAMERA_MOVEMENTS = [
    "Auto / Smooth Cinematic",
    "Slow Push-In",
    "Slow Pull-Out",
    "Wide Establishing Pan",
    "Tracking Follow Shot",
    "Low-Angle Hero Shot",
    "Close-Up Character Expression",
    "Aerial Crane Reveal",
]

MODEL_NEGATIVE_SUPPORT = {
    "wan": (True, "Supported (applied to Wan CLIP conditioning)"),
    "ltx": (True, "Supported (applied to LTX conditioning)"),
    "sdxl": (True, "Supported"),
    "flux": (False, "Not supported by FLUX (ignored by model)"),
}


@dataclass
class CharacterDef:
    name: str
    appearance: str = ""
    costume: str = ""
    reference_image_path: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "appearance": self.appearance,
            "costume": self.costume,
            "reference_image_path": self.reference_image_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CharacterDef":
        return cls(
            name=str(data.get("name", "")).strip(),
            appearance=str(data.get("appearance", "")).strip(),
            costume=str(data.get("costume", "")).strip(),
            reference_image_path=str(data.get("reference_image_path", "")).strip(),
        )


@dataclass
class VisualBible:
    art_direction: str = ""
    historical_period: str = ""
    environment_desc: str = ""
    color_palette: str = ""
    lighting_style: str = ""
    camera_language: str = ""
    animation_style: str = ""
    default_reference_image: str = ""
    characters: list[CharacterDef] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "art_direction": self.art_direction,
            "historical_period": self.historical_period,
            "environment_desc": self.environment_desc,
            "color_palette": self.color_palette,
            "lighting_style": self.lighting_style,
            "camera_language": self.camera_language,
            "animation_style": self.animation_style,
            "default_reference_image": self.default_reference_image,
            "characters": [c.to_dict() for c in self.characters],
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "VisualBible":
        if not isinstance(data, dict):
            return cls()
        chars = [CharacterDef.from_dict(c) for c in data.get("characters", []) if isinstance(c, dict)]
        return cls(
            art_direction=str(data.get("art_direction", "")).strip(),
            historical_period=str(data.get("historical_period", "")).strip(),
            environment_desc=str(data.get("environment_desc", "")).strip(),
            color_palette=str(data.get("color_palette", "")).strip(),
            lighting_style=str(data.get("lighting_style", "")).strip(),
            camera_language=str(data.get("camera_language", "")).strip(),
            animation_style=str(data.get("animation_style", "")).strip(),
            default_reference_image=str(data.get("default_reference_image", "")).strip(),
            characters=chars,
        )


def _dedup_terms(parts: list[str]) -> str:
    seen = set()
    ordered = []
    for part in parts:
        for token in (part or "").split(","):
            clean = token.strip()
            if not clean:
                continue
            key = clean.lower()
            if key not in seen:
                seen.add(key)
                ordered.append(clean)
    return ", ".join(ordered)


class PromptBuilder:
    """Assembles consistent scene prompts & negative prompts from project Visual Bible + scene."""

    @staticmethod
    def resolve_reference_image(project, scene) -> str:
        if getattr(scene, "reference_image_path", ""):
            return scene.reference_image_path
        vb = VisualBible.from_dict(getattr(project, "visual_bible", {}))
        text_blob = f"{scene.title} {scene.prompt} {getattr(scene, 'character_tags', '')}".lower()
        for ch in vb.characters:
            if ch.name and ch.name.lower() in text_blob and ch.reference_image_path:
                return ch.reference_image_path
        return vb.default_reference_image

    @staticmethod
    def build_scene_prompt(project, scene) -> str:
        segments: list[str] = []

        preset_name = getattr(project, "visual_style_preset", "") or "Cinematic 3D Animation"
        preset_desc = VISUAL_STYLE_PRESETS.get(preset_name, "")
        if preset_desc:
            segments.append(preset_desc)
        if getattr(project, "visual_style", "").strip():
            segments.append(project.visual_style.strip())

        vb = VisualBible.from_dict(getattr(project, "visual_bible", {}))
        if vb.art_direction:
            segments.append(vb.art_direction)
        if vb.historical_period:
            segments.append(f"Historical setting: {vb.historical_period}")
        if vb.environment_desc:
            segments.append(vb.environment_desc)

        # Match recurring characters relevant to this scene
        tags_raw = getattr(scene, "character_tags", "") or ""
        tag_set = {t.strip().lower() for t in tags_raw.split(",") if t.strip()}
        search_text = f"{scene.title} {scene.description} {scene.prompt}".lower()

        for ch in vb.characters:
            if not ch.name:
                continue
            if ch.name.lower() in tag_set or ch.name.lower() in search_text:
                desc_bits = [ch.name]
                if ch.appearance:
                    desc_bits.append(ch.appearance)
                if ch.costume:
                    desc_bits.append(f"wearing {ch.costume}")
                segments.append(", ".join(desc_bits))

        if getattr(scene, "prompt", "").strip():
            segments.append(scene.prompt.strip())

        cam = getattr(scene, "camera_movement", "").strip()
        if cam and cam != "Auto / Smooth Cinematic":
            segments.append(cam)
        elif vb.camera_language:
            segments.append(vb.camera_language)

        if vb.lighting_style:
            segments.append(vb.lighting_style)
        if vb.color_palette:
            segments.append(f"Color palette: {vb.color_palette}")
        if vb.animation_style:
            segments.append(vb.animation_style)

        segments.append("consistent character design and environment continuity across shots")
        return ", ".join(s for s in segments if s)

    @staticmethod
    def build_negative_prompt(project, scene) -> str:
        parts = []
        style_preset = get_style_preset(
            getattr(project, "visual_style_preset", "Cinematic 3D Animation"),
            media_type="video",
        )
        if style_preset.negative_prompt:
            parts.append(style_preset.negative_prompt)
        if getattr(scene, "inherit_negative_prompt", True):
            g_neg = getattr(project, "global_negative_prompt", "") or ""
            if g_neg.strip():
                parts.append(g_neg.strip())
        s_neg = getattr(scene, "negative_prompt", "") or ""
        if s_neg.strip():
            parts.append(s_neg.strip())
        return _dedup_terms(parts)

    @staticmethod
    def negative_support_note(pipeline_type: str) -> tuple[bool, str]:
        return MODEL_NEGATIVE_SUPPORT.get(
            (pipeline_type or "wan").lower(),
            (True, "Supported"),
        )
