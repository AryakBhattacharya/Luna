"""Unified visual style and creative template registry shared by Image and Video generation."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StylePreset:
    id: str
    name: str
    media_scope: str  # "image" | "video" | "both"
    description: str
    positive_prompt: str
    negative_prompt: str
    lighting: str
    texture: str
    color_treatment: str
    composition: str
    preferred_families: tuple[str, ...]
    preview_colors: tuple[str, str] = ("#3B82F6", "#1E293B")
    motion_guidance: str = ""

    def build_positive_fragment(self, for_video: bool = False) -> str:
        parts = [
            self.positive_prompt,
            self.lighting,
            self.texture,
            self.color_treatment,
            self.composition,
        ]
        if for_video and self.motion_guidance:
            parts.append(self.motion_guidance)
        return ", ".join(p for p in parts if p)


@dataclass(frozen=True)
class CreativeTemplate:
    id: str
    name: str
    description: str
    layout_guidance: str


CREATIVE_TEMPLATES: dict[str, CreativeTemplate] = {
    "none": CreativeTemplate(
        id="none",
        name="None (Freeform)",
        description="Standard composition without template constraints.",
        layout_guidance="",
    ),
    "poster": CreativeTemplate(
        id="poster",
        name="Poster",
        description="Bold focal hierarchy with clean negative space for headline placement.",
        layout_guidance="poster composition, strong central focal point, balanced negative space for typography",
    ),
    "interior_design": CreativeTemplate(
        id="interior_design",
        name="Interior Design",
        description="Architectural interior framing with spatial depth and material clarity.",
        layout_guidance="interior design showcase, eye-level architectural perspective, balanced room geometry",
    ),
    "logo": CreativeTemplate(
        id="logo",
        name="Logo",
        description="Clean iconic emblem centered on a simple uncluttered background.",
        layout_guidance="clean graphic emblem, centered mark, crisp edges, uncluttered solid background",
    ),
    "product_shot": CreativeTemplate(
        id="product_shot",
        name="Product Shot",
        description="Commercial studio framing highlighting surface finish and form.",
        layout_guidance="commercial product framing, sharp subject focus, clean studio backdrop",
    ),
    "character_sheet": CreativeTemplate(
        id="character_sheet",
        name="Character Sheet",
        description="Consistent character proportions and clear silhouette readability.",
        layout_guidance="character design reference, clear full-body silhouette, consistent proportions",
    ),
}


IMAGE_STYLES: dict[str, StylePreset] = {
    "photorealistic": StylePreset(
        id="photorealistic",
        name="Photorealistic",
        media_scope="image",
        description="True-to-life camera photograph with natural anatomy, skin/material textures, and real lighting.",
        positive_prompt="raw candid photograph, shot on full-frame DSLR, 50mm lens, realistic human and animal anatomy, natural proportions",
        negative_prompt="anime, manga, cartoon, 2d illustration, cel shading, digital painting, comic, sketch, CGI render, plastic skin, airbrushed",
        lighting="natural real-world lighting, soft realistic shadows, authentic highlights",
        texture="lifelike skin pores, natural fabric weave, real surface micro-texture, sharp photographic detail",
        color_treatment="true-to-life natural color science, balanced exposure",
        composition="authentic camera framing, natural depth of field",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#10B981", "#0F172A"),
    ),
    "cinematic": StylePreset(
        id="cinematic",
        name="Cinematic",
        media_scope="image",
        description="35mm motion-picture still with dramatic lighting, shallow depth of field, and filmic grading.",
        positive_prompt="cinematic film still, shot on 35mm anamorphic lens, atmospheric depth",
        negative_prompt="anime, cartoon, flat lighting, amateur snapshot, watermark, text, lowres",
        lighting="dramatic motivated key light, subtle rim lighting, volumetric atmosphere",
        texture="fine 35mm film grain, realistic materials and skin texture",
        color_treatment="cinematic teal-and-amber or filmic color grading, rich contrast",
        composition="widescreen cinematic framing, shallow depth of field, rule of thirds",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#F59E0B", "#1E1B4B"),
    ),
    "digital_art": StylePreset(
        id="digital_art",
        name="Digital Art",
        media_scope="image",
        description="Polished contemporary concept art with expressive brushwork and vibrant lighting.",
        positive_prompt="contemporary digital concept art, detailed digital painting, expressive brushwork",
        negative_prompt="blurry, muddy colors, deformed anatomy, watermark, text, low quality",
        lighting="sculptural key lighting, luminous rim highlights",
        texture="painterly digital brushwork, crisp focal detail",
        color_treatment="rich saturated palette with harmonious tonal contrast",
        composition="dynamic concept-art framing, clear focal hierarchy",
        preferred_families=("general", "photorealistic", "anime"),
        preview_colors=("#8B5CF6", "#1E1B4B"),
    ),
    "3d_render": StylePreset(
        id="3d_render",
        name="3D Render",
        media_scope="image",
        description="Physically based 3D CGI render with clean geometry, ray-traced lighting, and subsurface scattering.",
        positive_prompt="high-end 3D CGI render, Octane and Blender Cycles quality, physically based materials",
        negative_prompt="2d sketch, flat cel shading, blurry, noisy, low poly, watermark",
        lighting="ray-traced global illumination, soft area lights, accurate specular reflections",
        texture="smooth PBR shaders, subsurface scattering, micro-surface roughness",
        color_treatment="clean studio color balance, crisp tonal separation",
        composition="clean 3D camera framing, controlled depth of field",
        preferred_families=("general", "photorealistic", "flux"),
        preview_colors=("#06B6D4", "#0F172A"),
    ),
    "anime": StylePreset(
        id="anime",
        name="Anime",
        media_scope="image",
        description="Japanese anime illustration with crisp linework, cel/soft shading, and expressive eyes.",
        positive_prompt="Japanese anime illustration, crisp clean lineart, cel-shaded anime art style",
        negative_prompt="photorealistic, real life photo, 3d cgi render, character sheet, turnaround, multiple views, reference sheet, collage, split screen, blurry, bad anatomy, extra fingers",
        lighting="clean cel-shaded lighting with luminous anime rim highlights",
        texture="smooth clean ink lines, crisp flat and gradient anime shading",
        color_treatment="vibrant anime color palette, luminous highlights",
        composition="single coherent anime scene",
        preferred_families=("anime", "general"),
        preview_colors=("#EC4899", "#311042"),
    ),
    "illustration": StylePreset(
        id="illustration",
        name="Illustration",
        media_scope="image",
        description="Editorial book/magazine illustration with deliberate linework and stylized forms.",
        positive_prompt="editorial illustration, expressive ink and gouache style, stylized artistic rendering",
        negative_prompt="raw photograph, 3d cgi, noisy, blurry, watermark, text",
        lighting="illustrative directional lighting, clear value grouping",
        texture="tactile ink lines and subtle paper tooth",
        color_treatment="curated editorial color harmony",
        composition="thoughtful narrative framing, clear silhouette readability",
        preferred_families=("anime", "general"),
        preview_colors=("#F97316", "#27160C"),
    ),
    "watercolor": StylePreset(
        id="watercolor",
        name="Watercolor",
        media_scope="image",
        description="Traditional watercolor painting with translucent pigment washes and cold-press paper grain.",
        positive_prompt="traditional watercolor painting, translucent pigment washes, wet-on-wet blooms, delicate ink accents",
        negative_prompt="photorealistic, 3d render, heavy digital airbrush, neon plastic, harsh CGI",
        lighting="luminous white-paper highlights, soft diffused light",
        texture="cold-press watercolor paper grain, organic pigment granulation",
        color_treatment="soft layered watercolor palette with natural color bleeding",
        composition="airy artistic framing with breathing room around edges",
        preferred_families=("general", "anime", "photorealistic"),
        preview_colors=("#38BDF8", "#1E293B"),
    ),
    "oil_painting": StylePreset(
        id="oil_painting",
        name="Oil Painting",
        media_scope="image",
        description="Classical oil-on-canvas painting with rich impasto brushwork and chiaroscuro depth.",
        positive_prompt="classical oil painting on canvas, visible expressive impasto brushstrokes, museum fine art",
        negative_prompt="digital photograph, anime, vector graphic, flat shading, plastic texture",
        lighting="rich chiaroscuro directional light, warm glowing highlights",
        texture="thick oil paint impasto, woven canvas texture",
        color_treatment="deep museum pigments, warm ochre and rich shadow tones",
        composition="classical fine-art framing and balanced tonal massing",
        preferred_families=("general", "photorealistic"),
        preview_colors=("#D97706", "#29180B"),
    ),
    "vintage_photography": StylePreset(
        id="vintage_photography",
        name="Vintage Photography",
        media_scope="image",
        description="Authentic analog film photograph from the 1960s–1980s with organic grain and lens character.",
        positive_prompt="authentic vintage analog film photograph, Kodachrome 35mm film, classic manual lens character",
        negative_prompt="modern digital HDR, anime, cartoon, 3d render, neon CGI",
        lighting="natural ambient daylight or tungsten practicals",
        texture="organic analog film grain, subtle vintage lens softness",
        color_treatment="warm nostalgic Kodachrome tones, gentle faded blacks",
        composition="candid documentary vintage framing",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#EAB308", "#2E2212"),
    ),
    "minimalist": StylePreset(
        id="minimalist",
        name="Minimalist",
        media_scope="image",
        description="Clean, uncluttered composition with generous negative space and restrained color.",
        positive_prompt="minimalist visual composition, clean geometric simplicity, uncluttered negative space",
        negative_prompt="cluttered background, busy details, maximalist, noisy, text, watermark",
        lighting="soft even studio or architectural daylight",
        texture="clean refined surfaces, crisp edges",
        color_treatment="restrained monochrome or muted two-tone palette",
        composition="generous negative space, deliberate minimal balance",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#94A3B8", "#0F172A"),
    ),
    "fantasy": StylePreset(
        id="fantasy",
        name="Fantasy",
        media_scope="image",
        description="Epic high-fantasy worldbuilding with rich atmosphere, arcane detail, and dramatic scale.",
        positive_prompt="epic high-fantasy artwork, intricate mythical craftsmanship, atmospheric worldbuilding",
        negative_prompt="modern technology, mundane office, flat lighting, blurry, low quality",
        lighting="dramatic god-rays, magical bioluminescent or torchlight accents",
        texture="detailed forged metal, weathered stone, rich woven fabrics",
        color_treatment="lush jewel tones and atmospheric depth",
        composition="sweeping sense of scale, heroic or mythic framing",
        preferred_families=("general", "photorealistic", "anime"),
        preview_colors=("#A855F7", "#1A1033"),
    ),
    "documentary_photography": StylePreset(
        id="documentary_photography",
        name="Documentary Photography",
        media_scope="image",
        description="Unstaged photojournalistic realism with authentic environments and restrained color.",
        positive_prompt="authentic documentary photojournalism, 35mm reportage lens, candid real-world moment",
        negative_prompt="staged studio glamour, anime, cartoon, fantasy CGI, heavy retouching, oversaturated HDR",
        lighting="available natural light, unmanipulated shadows",
        texture="crisp real-world detail, authentic environmental wear",
        color_treatment="restrained natural documentary color grading",
        composition="observational eye-level reportage framing",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#64748B", "#0F172A"),
    ),
    "architectural_visualization": StylePreset(
        id="architectural_visualization",
        name="Architectural Visualization",
        media_scope="image",
        description="Photoreal architectural photography/visualization with accurate perspective and materials.",
        positive_prompt="architectural visualization photography, tilt-shift lens, crisp vertical lines, realistic structural materials",
        negative_prompt="warped perspective, cartoon, anime, messy clutter, distorted geometry",
        lighting="golden-hour or crisp daylight architectural illumination, natural interior bounce light",
        texture="concrete, timber grain, brushed metal, realistic glass reflections",
        color_treatment="clean neutral architectural palette",
        composition="balanced wide architectural perspective with straight verticals",
        preferred_families=("photorealistic", "flux", "general"),
        preview_colors=("#0EA5E9", "#0C192C"),
    ),
    "surrealism": StylePreset(
        id="surrealism",
        name="Surrealism",
        media_scope="image",
        description="Dreamlike surrealist imagery blending realistic rendering with impossible spatial juxtapositions.",
        positive_prompt="fine-art surrealist imagery, dreamlike impossible juxtaposition, crisp symbolic detail",
        negative_prompt="generic cliché, blurry, muddy, low resolution, watermark",
        lighting="uncanny crisp dreamlike illumination, long poetic shadows",
        texture="hyper-clear tactile surfaces contrasted with ethereal atmosphere",
        color_treatment="evocative dreamlike tonal contrast",
        composition="striking unexpected perspective and symbolic balance",
        preferred_families=("photorealistic", "general", "flux"),
        preview_colors=("#EC4899", "#1E1B4B"),
    ),
}


VIDEO_STYLES: dict[str, StylePreset] = {
    "Cinematic 3D Animation": StylePreset(
        id="Cinematic 3D Animation",
        name="Cinematic 3D Animation",
        media_scope="video",
        description="High-quality 3D animated storytelling with detailed geometry, consistent proportions, and volumetric light.",
        positive_prompt="cinematic 3D animated film, detailed 3D geometry and materials, consistent character proportions",
        negative_prompt="photorealistic live-action stock, flickering, warped limbs, blurry, watermark, text, static frame",
        lighting="volumetric cinematic lighting, atmospheric depth, soft rim highlights",
        texture="high-craft stylized PBR materials, clean surface detail",
        color_treatment="rich theatrical animated color grading",
        composition="film-quality framing, deliberate depth",
        preferred_families=("video",),
        preview_colors=("#8B5CF6", "#1E1B4B"),
        motion_guidance="physically believable fluid character motion, smooth deliberate camera movement",
    ),
    "Animated Storybook": StylePreset(
        id="Animated Storybook",
        name="Animated Storybook",
        media_scope="video",
        description="Warm illustrated storybook animation with tactile textures, soft light, and rich controlled colors.",
        positive_prompt="animated storybook illustration, warm tactile miniature-world feel, consistent illustrated characters",
        negative_prompt="harsh photorealism, gritty horror, flickering, deformed faces, static frame, watermark",
        lighting="soft golden rim lighting, gentle diffused warmth",
        texture="hand-crafted paper, wood, and fabric storybook textures",
        color_treatment="rich controlled storybook color palette",
        composition="inviting picture-book framing",
        preferred_families=("video",),
        preview_colors=("#F59E0B", "#2D1B0B"),
        motion_guidance="smooth gentle animated motion, steady storybook camera drift",
    ),
    "Stylized Historical Animation": StylePreset(
        id="Stylized Historical Animation",
        name="Stylized Historical Animation",
        media_scope="video",
        description="Period-accurate stylized animation with painterly detail and dramatic chiaroscuro lighting.",
        positive_prompt="stylized historical animation, period-accurate architecture and attire, painterly surface craft",
        negative_prompt="modern clothing, modern buildings, neon signs, flickering, deformed anatomy, static frame",
        lighting="dramatic chiaroscuro lighting, warm torchlight and natural sky",
        texture="rich painterly surface detail, aged stone and woven period cloth",
        color_treatment="cohesive historical animated short-film palette",
        composition="sweeping historical establishing and character framing",
        preferred_families=("video",),
        preview_colors=("#D97706", "#1C140D"),
        motion_guidance="measured dramatic camera pan, authentic period character movement",
    ),
    "Stylized 3D Feature": StylePreset(
        id="Stylized 3D Feature",
        name="Stylized 3D Feature",
        media_scope="video",
        description="Theatrical 3D feature animation with expressive faces, subsurface scattering, and vibrant light.",
        positive_prompt="stylized 3D feature animation aesthetic, appealing rounded silhouettes, expressive facial animation",
        negative_prompt="uncanny realism, flat 2d, flickering, stiff puppetry, watermark, static frame",
        lighting="vibrant atmospheric theatrical lighting, soft bounce fill",
        texture="soft subsurface scattering, clean feature-film shaders",
        color_treatment="vibrant expressive feature-film palette",
        composition="theatrical animated framing with clear silhouette focus",
        preferred_families=("video",),
        preview_colors=("#06B6D4", "#172554"),
        motion_guidance="lively expressive character acting, dynamic smooth camera",
    ),
    "Photorealistic Cinematic": StylePreset(
        id="Photorealistic Cinematic",
        name="Photorealistic Cinematic",
        media_scope="video",
        description="Live-action 35mm cinema with realistic materials, film lighting, and physically plausible motion.",
        positive_prompt="photorealistic 35mm live-action cinema, realistic physical materials, natural human anatomy",
        negative_prompt="anime, cartoon, 3d animation, cel shading, plastic skin, flickering, morphing artifacts, static frame",
        lighting="film-grade motivated lighting, consistent environmental illumination",
        texture="natural skin, fabric, and environmental micro-textures, subtle 35mm grain",
        color_treatment="filmic cinematic color grading, natural contrast",
        composition="anamorphic depth of field, grounded live-action framing",
        preferred_families=("video",),
        preview_colors=("#10B981", "#0F172A"),
        motion_guidance="physically plausible natural movement, steady stabilized camera motion",
    ),
    "Dark Fantasy Animation": StylePreset(
        id="Dark Fantasy Animation",
        name="Dark Fantasy Animation",
        media_scope="video",
        description="Moody gothic fantasy animation with atmospheric fog, dramatic fire/moonlight, and high contrast.",
        positive_prompt="dark fantasy stylized animation, intricate gothic architecture and armor, moody worldbuilding",
        negative_prompt="bright cheerful cartoon, modern urban, flickering, lowres, watermark, static frame",
        lighting="dramatic torchlight and cold moonlight, volumetric fog shafts",
        texture="weathered gothic stone, etched metal, flowing dark cloaks",
        color_treatment="high-contrast moody slate, deep indigo, and ember gold",
        composition="dramatic low-angle and atmospheric depth framing",
        preferred_families=("video",),
        preview_colors=("#A855F7", "#110B1F"),
        motion_guidance="brooding deliberate camera glide, swirling mist and cloth physics",
    ),
    "Watercolor Storybook": StylePreset(
        id="Watercolor Storybook",
        name="Watercolor Storybook",
        media_scope="video",
        description="Poetic animated watercolor with delicate ink lines, layered washes, and textured paper grain.",
        positive_prompt="animated watercolor storybook, delicate ink outlines, layered translucent watercolor washes",
        negative_prompt="photorealistic, harsh 3d cgi, neon, flickering, muddy artifacts, static frame",
        lighting="soft luminous paper-white highlights, gentle ambient light",
        texture="textured cold-press paper grain, organic pigment edges",
        color_treatment="warm nostalgic watercolor palette",
        composition="poetic storybook framing with soft vignettes",
        preferred_families=("video",),
        preview_colors=("#38BDF8", "#1E293B"),
        motion_guidance="gentle poetic motion, smooth fluid transitions",
    ),
    "Documentary": StylePreset(
        id="Documentary",
        name="Documentary",
        media_scope="video",
        description="Naturalistic real-world presentation with restrained grading and authentic camera behaviour.",
        positive_prompt="naturalistic documentary footage, authentic real-world environment, observational realism",
        negative_prompt="anime, fantasy CGI, exaggerated sci-fi effects, oversaturated neon, flickering, static frame",
        lighting="natural balanced daylight and authentic ambient lighting",
        texture="clean realistic environmental textures, authentic detail",
        color_treatment="restrained natural documentary color grading",
        composition="clear establishing shots and eye-level observational framing",
        preferred_families=("video",),
        preview_colors=("#64748B", "#0F172A"),
        motion_guidance="authentic handheld or measured tripod pan, natural real-time motion",
    ),
}


# Mapping between shared style IDs across Image <-> Video for cross-media consistency (Part 7).
IMAGE_TO_VIDEO_STYLE_MAP: dict[str, str] = {
    "photorealistic": "Photorealistic Cinematic",
    "cinematic": "Photorealistic Cinematic",
    "documentary_photography": "Documentary",
    "vintage_photography": "Documentary",
    "architectural_visualization": "Photorealistic Cinematic",
    "3d_render": "Cinematic 3D Animation",
    "digital_art": "Stylized 3D Feature",
    "anime": "Animated Storybook",
    "illustration": "Animated Storybook",
    "watercolor": "Watercolor Storybook",
    "oil_painting": "Stylized Historical Animation",
    "fantasy": "Dark Fantasy Animation",
    "minimalist": "Photorealistic Cinematic",
    "surrealism": "Dark Fantasy Animation",
}


def get_style_preset(style_id_or_name: str, media_type: str = "image") -> StylePreset:
    """Resolve a style preset by ID or display name for image or video."""
    key = (style_id_or_name or "").strip()
    if media_type == "video":
        if key in VIDEO_STYLES:
            return VIDEO_STYLES[key]
        low = key.lower().replace(" ", "_")
        for preset in VIDEO_STYLES.values():
            if preset.name.lower() == key.lower() or preset.id.lower() == key.lower():
                return preset
        if low in IMAGE_TO_VIDEO_STYLE_MAP:
            return VIDEO_STYLES[IMAGE_TO_VIDEO_STYLE_MAP[low]]
        return VIDEO_STYLES["Cinematic 3D Animation"]

    low = key.lower().replace(" ", "_")
    if low in IMAGE_STYLES:
        return IMAGE_STYLES[low]
    for preset in IMAGE_STYLES.values():
        if preset.name.lower() == key.lower():
            return preset
    # Map video preset names back to closest image style
    reverse = {
        "photorealistic cinematic": "photorealistic",
        "cinematic 3d animation": "3d_render",
        "animated storybook": "illustration",
        "stylized historical animation": "oil_painting",
        "stylized 3d feature": "3d_render",
        "dark fantasy animation": "fantasy",
        "watercolor storybook": "watercolor",
        "documentary": "documentary_photography",
    }
    mapped = reverse.get(key.lower(), "photorealistic")
    return IMAGE_STYLES[mapped]


def map_image_style_to_video(image_style_id: str) -> str:
    """Return the corresponding video style preset name for an image style ID."""
    return IMAGE_TO_VIDEO_STYLE_MAP.get((image_style_id or "").lower(), "Photorealistic Cinematic")
