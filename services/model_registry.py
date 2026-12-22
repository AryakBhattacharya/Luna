"""Model capability registry and style-aware routing for local ComfyUI models."""

from dataclasses import dataclass
import re

from services.style_system import StylePreset


@dataclass(frozen=True)
class ModelCapability:
    provider: str
    pipeline: str  # "sdxl" | "flux" | "wan" | "ltx"
    model_id: str
    display_name: str
    version: str
    style_family: str  # "photorealistic" | "anime" | "general" | "flux" | "video"
    supported_tasks: tuple[str, ...]
    supported_styles: tuple[str, ...]
    supports_negative_prompt: bool = True
    supports_reference_image: bool = True
    supports_seed: bool = True
    default_steps: int = 25
    default_cfg: float = 6.5
    default_sampler: str = "dpmpp_2m"
    default_scheduler: str = "karras"
    known_limitations: str = ""


_PHOTOREAL_STYLES = (
    "photorealistic",
    "cinematic",
    "documentary_photography",
    "vintage_photography",
    "architectural_visualization",
    "minimalist",
    "surrealism",
    "digital_art",
    "3d_render",
    "oil_painting",
    "watercolor",
    "fantasy",
)

_ANIME_STYLES = (
    "anime",
    "illustration",
    "digital_art",
    "watercolor",
    "fantasy",
)

_GENERAL_IMAGE_STYLES = _PHOTOREAL_STYLES + ("anime", "illustration")

_VIDEO_STYLES = (
    "Cinematic 3D Animation",
    "Animated Storybook",
    "Stylized Historical Animation",
    "Stylized 3D Feature",
    "Photorealistic Cinematic",
    "Dark Fantasy Animation",
    "Watercolor Storybook",
    "Documentary",
)


def classify_checkpoint(model_id: str, pipeline: str = "sdxl") -> ModelCapability:
    """Build a ModelCapability entry from a ComfyUI checkpoint/diffusion model filename."""
    low = (model_id or "").lower()

    if pipeline in ("wan", "ltx"):
        return ModelCapability(
            provider="comfyui",
            pipeline=pipeline,
            model_id=model_id,
            display_name=model_id,
            version="2.1" if "2.1" in low else ("2.2" if "2.2" in low else "1.0"),
            style_family="video",
            supported_tasks=("text_to_video", "image_to_video"),
            supported_styles=_VIDEO_STYLES,
            supports_negative_prompt=True,
            supports_reference_image=True,
            supports_seed=True,
            default_steps=20,
            default_cfg=6.0 if pipeline == "wan" else 3.0,
            default_sampler="uni_pc" if pipeline == "wan" else "euler",
            default_scheduler="simple",
            known_limitations="8 GB VRAM requires --lowvram and ~480p base resolution.",
        )

    if pipeline == "flux":
        if "kontext" in low:
            return ModelCapability(
                provider="comfyui",
                pipeline="flux",
                model_id=model_id,
                display_name="FLUX.1 Kontext [dev]",
                version="Kontext",
                style_family="flux",
                supported_tasks=("text_to_image", "image_reference", "image_edit"),
                supported_styles=_GENERAL_IMAGE_STYLES,
                supports_negative_prompt=False,
                supports_reference_image=True,
                supports_seed=True,
                default_steps=20,
                default_cfg=1.0,
                default_sampler="euler",
                default_scheduler="simple",
                known_limitations="Native instruction-based image editing model. Negative prompts are ignored.",
            )
        return ModelCapability(
            provider="comfyui",
            pipeline="flux",
            model_id=model_id,
            display_name=model_id,
            version="FLUX.1",
            style_family="flux",
            supported_tasks=("text_to_image",),
            supported_styles=_GENERAL_IMAGE_STYLES,
            supports_negative_prompt=False,
            supports_reference_image=False,
            supports_seed=True,
            default_steps=20,
            default_cfg=1.0,
            default_sampler="euler",
            default_scheduler="simple",
            known_limitations="Negative prompts are ignored by FLUX.",
        )

    # SDXL checkpoints: classify by known model family
    if "realvisxl" in low and "lightning" in low:
        return ModelCapability(
            provider="comfyui",
            pipeline="sdxl",
            model_id=model_id,
            display_name="RealVisXL V5.0 Lightning",
            version="5.0-Lightning",
            style_family="photorealistic",
            supported_tasks=("text_to_image", "image_reference"),
            supported_styles=_PHOTOREAL_STYLES,
            default_steps=6,
            default_cfg=2.0,
            default_sampler="dpmpp_sde",
            default_scheduler="karras",
            known_limitations="Lightning distillation; keep CFG 1.5–2.5 and 5–8 steps. Not suited for anime.",
        )

    if "realvisxl" in low:
        return ModelCapability(
            provider="comfyui",
            pipeline="sdxl",
            model_id=model_id,
            display_name="RealVisXL V5.0",
            version="5.0",
            style_family="photorealistic",
            supported_tasks=("text_to_image", "image_reference"),
            supported_styles=_PHOTOREAL_STYLES,
            default_steps=25,
            default_cfg=6.5,
            default_sampler="dpmpp_2m",
            default_scheduler="karras",
            known_limitations="Photorealistic SDXL checkpoint; not suited for 2D anime.",
        )

    if "juggernautxl" in low:
        return ModelCapability(
            provider="comfyui",
            pipeline="sdxl",
            model_id=model_id,
            display_name="Juggernaut XL v8",
            version="8.0",
            style_family="photorealistic",
            supported_tasks=("text_to_image", "image_reference"),
            supported_styles=_PHOTOREAL_STYLES,
            default_steps=25,
            default_cfg=6.5,
            default_sampler="dpmpp_2m",
            default_scheduler="karras",
            known_limitations="Photorealistic/cinematic SDXL checkpoint; not suited for 2D anime.",
        )

    if "ponyrealism" in low:
        return ModelCapability(
            provider="comfyui",
            pipeline="sdxl",
            model_id=model_id,
            display_name="Pony Realism v2.1",
            version="2.1",
            style_family="photorealistic",
            supported_tasks=("text_to_image", "image_reference"),
            supported_styles=_PHOTOREAL_STYLES,
            default_steps=25,
            default_cfg=6.0,
            default_sampler="dpmpp_2m",
            default_scheduler="karras",
            known_limitations="Pony-based photorealism; less natural for landscapes/architecture than RealVisXL.",
        )

    anime_markers = (
        "animagine",
        "animapencil",
        "hassaku",
        "autismmix",
        "ponydiffusion",
        "prefectpony",
        "sympony",
        "mfcgpdxl",
        "drpibbpony",
        "babesbystableyogi",
        "anime",
        "hentai",
        "pony",
    )
    if any(m in low for m in anime_markers):
        return ModelCapability(
            provider="comfyui",
            pipeline="sdxl",
            model_id=model_id,
            display_name=model_id,
            version="SDXL",
            style_family="anime",
            supported_tasks=("text_to_image", "image_reference"),
            supported_styles=_ANIME_STYLES,
            default_steps=25,
            default_cfg=6.5,
            default_sampler="dpmpp_2m",
            default_scheduler="karras",
            known_limitations="Anime/Pony-biased checkpoint; cannot produce genuine photorealistic photographs.",
        )

    return ModelCapability(
        provider="comfyui",
        pipeline="sdxl",
        model_id=model_id,
        display_name=model_id,
        version="SDXL",
        style_family="general",
        supported_tasks=("text_to_image", "image_reference"),
        supported_styles=_GENERAL_IMAGE_STYLES,
        default_steps=25,
        default_cfg=6.5,
        default_sampler="dpmpp_2m",
        default_scheduler="karras",
    )


_EXPLICIT_TERMS = (
    "nude", "naked", "nsfw", "topless", "bottomless", "undress", "unclothed",
    "lingerie", "bikini", "erotic", "explicit", "hentai", "ecchi", "uncensored",
    "boudoir", "sensual", "breasts", "nipples", "pussy", "cock", "sex",
)


def is_explicit_request(text: str) -> bool:
    """Return True if the prompt asks for explicit, adult, or undressed content."""
    low = (text or "").lower()
    return any(re.search(rf"\b{re.escape(t)}\b", low) for t in _EXPLICIT_TERMS)


def _photorealistic_rank(cap: ModelCapability) -> tuple[int, str]:
    low = cap.model_id.lower()
    if "realvisxl" in low and "lightning" in low:
        return (0, low)
    if "realvisxl" in low:
        return (1, low)
    if "juggernautxl" in low:
        return (2, low)
    if "ponyrealism" in low:
        return (3, low)
    return (10, low)


def _anime_rank(cap: ModelCapability) -> tuple[int, str]:
    low = cap.model_id.lower()
    if "animagine" in low:
        return (0, low)
    if "animapencil" in low:
        return (1, low)
    if "ponydiffusion" in low:
        return (2, low)
    return (10, low)


def _explicit_photoreal_rank(cap: ModelCapability) -> tuple[int, str]:
    low = cap.model_id.lower()
    if "ponyrealism" in low:
        return (0, low)
    if "babesbystableyogi" in low:
        return (1, low)
    if "juggernautxl" in low:
        return (2, low)
    if "realvisxl" in low and "lightning" not in low:
        return (3, low)
    return (10, low)


def _explicit_anime_rank(cap: ModelCapability) -> tuple[int, str]:
    low = cap.model_id.lower()
    if "hassaku" in low:
        return (0, low)
    if "autismmix" in low:
        return (1, low)
    if "prefectpony" in low:
        return (2, low)
    if "ponydiffusion" in low:
        return (3, low)
    return (10, low)


def select_best_model(
    installed_models: list[tuple[str, str]],
    style: StylePreset,
    explicit_model: str = "",
    has_references: bool = False,
    is_explicit: bool = False,
) -> tuple[ModelCapability | None, str]:
    """
    Select the best compatible model for `style`, or validate `explicit_model`.
    Returns (ModelCapability | None, warning_message).
    """
    if not installed_models:
        return None, "No local generation models found."

    caps = [classify_checkpoint(mid, pipe) for pipe, mid in installed_models]

    if explicit_model:
        chosen = next((c for c in caps if c.model_id == explicit_model), None)
        if chosen is None:
            chosen = classify_checkpoint(explicit_model, caps[0].pipeline)
        warning = ""
        if style.id not in chosen.supported_styles:
            compatible = [c.model_id for c in caps if style.id in c.supported_styles]
            sug = f" Suggested compatible model: {compatible[0]}" if compatible else ""
            warning = (
                f"Selected model '{chosen.display_name}' ({chosen.style_family}) "
                f"does not reliably support '{style.name}'.{sug}"
            )
        return chosen, warning

    # Auto (Style-Aware) selection
    if is_explicit:
        sdxl_caps = [c for c in caps if c.pipeline == "sdxl"]
        if sdxl_caps:
            if style.id in ("anime", "illustration"):
                anime_explicit = [c for c in sdxl_caps if c.style_family == "anime"]
                if anime_explicit:
                    anime_explicit.sort(key=_explicit_anime_rank)
                    return anime_explicit[0], ""
            sdxl_caps.sort(key=_explicit_photoreal_rank)
            return sdxl_caps[0], ""

    # If reference image(s) are attached, prefer native image-editing models (e.g. FLUX.1 Kontext)
    if has_references:
        kontext_caps = [c for c in caps if "kontext" in c.model_id.lower()]
        if kontext_caps:
            return kontext_caps[0], ""

    compatible = [c for c in caps if style.id in c.supported_styles]
    if not compatible:
        # Fallback to general or first available, with explicit warning
        chosen = caps[0]
        return chosen, (
            f"No installed model natively supports '{style.name}'; "
            f"using '{chosen.display_name}' as fallback."
        )

    # Prefer models matching the style's preferred_families order
    for fam in style.preferred_families:
        fam_matches = [c for c in compatible if c.style_family == fam]
        if fam_matches:
            if fam == "photorealistic":
                fam_matches.sort(key=_photorealistic_rank)
            elif fam == "anime":
                fam_matches.sort(key=_anime_rank)
            return fam_matches[0], ""

    return compatible[0], ""
