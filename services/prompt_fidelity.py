"""Post-generation VLM prompt-fidelity validator (Part 14)."""

from dataclasses import dataclass, field
import json
import os
import re

from services.scene_understanding import ScenePlan


@dataclass
class FidelityReport:
    style_fidelity: str = "UNKNOWN"  # PASS | PARTIAL | FAIL | UNKNOWN
    subject_fidelity: str = "UNKNOWN"
    count_fidelity: str = "UNKNOWN"
    action_fidelity: str = "UNKNOWN"
    spatial_relationship_fidelity: str = "UNKNOWN"
    composition_fidelity: str = "UNKNOWN"
    overall_prompt_fidelity: str = "UNKNOWN"
    critical_failures: list[str] = field(default_factory=list)
    explanation: str = ""

    def to_dict(self) -> dict:
        return {
            "style_fidelity": self.style_fidelity,
            "subject_fidelity": self.subject_fidelity,
            "count_fidelity": self.count_fidelity,
            "action_fidelity": self.action_fidelity,
            "spatial_relationship_fidelity": self.spatial_relationship_fidelity,
            "composition_fidelity": self.composition_fidelity,
            "overall_prompt_fidelity": self.overall_prompt_fidelity,
            "critical_failures": self.critical_failures,
            "explanation": self.explanation,
        }


def validate_image_fidelity(
    image_path: str,
    original_prompt: str,
    applied_style_name: str,
    scene_plan: ScenePlan | None = None,
    llm_client=None,
) -> FidelityReport:
    """
    Evaluate a generated image against the user's prompt, style, and ScenePlan
    using a multimodal vision-language model (`LLMClient.analyze_image`).
    """
    if not image_path or not os.path.exists(image_path):
        return FidelityReport(
            overall_prompt_fidelity="FAIL",
            critical_failures=["Output image file missing"],
            explanation="Generated image file does not exist.",
        )

    if llm_client is None:
        from services.llm_client import LLMClient
        llm_client = LLMClient()

    plan_json = json.dumps(scene_plan.to_dict(), indent=2) if scene_plan else "{}"
    eval_prompt = (
        "You are a strict image-generation prompt-fidelity auditor.\n"
        f"Original user prompt: {original_prompt}\n"
        f"Requested visual style: {applied_style_name}\n"
        f"Expected ScenePlan:\n{plan_json}\n\n"
        "Inspect the image carefully and grade each dimension as PASS, PARTIAL, or FAIL.\n"
        "Be strict about:\n"
        "- Subject count (e.g., if 1 elephant is requested, 2+ elephants or a character sheet is FAIL).\n"
        "- Spatial relationship (e.g., 'standing on top of a ball' vs 'standing beside a ball' is FAIL).\n"
        "- Composition (e.g., character sheets, collages, or split panels when 1 scene is requested is FAIL).\n"
        "- Visual style (e.g., anime when Photorealistic is requested is FAIL).\n\n"
        "Return ONLY valid minified JSON with no markdown fences and no extra prose:\n"
        '{"style_fidelity":"PASS|PARTIAL|FAIL",'
        '"subject_fidelity":"PASS|PARTIAL|FAIL",'
        '"count_fidelity":"PASS|PARTIAL|FAIL",'
        '"action_fidelity":"PASS|PARTIAL|FAIL",'
        '"spatial_relationship_fidelity":"PASS|PARTIAL|FAIL",'
        '"composition_fidelity":"PASS|PARTIAL|FAIL",'
        '"overall_prompt_fidelity":"PASS|PARTIAL|FAIL",'
        '"critical_failures":["short string"],'
        '"explanation":"one short sentence"}'
    )
    try:
        raw = llm_client.analyze_image(image_path, eval_prompt)
        low_raw = (raw or "").lower()
        if any(tok in low_raw for tok in ("safety policy", "explicit content", "cannot evaluate", "i cannot", "against my", "nsfw", "prohibited")):
            return FidelityReport(overall_prompt_fidelity="UNKNOWN", explanation="")
        m = re.search(r"\{[\s\S]*\}", raw or "")
        if not m:
            return FidelityReport(explanation=f"Validator returned non-JSON: {(raw or '')[:160]}")
        data = json.loads(m.group(0))
        _blocked_terms = ("safety policy", "explicit", "nsfw", "nudity", "nude", "prohibited", "policy violation", "inappropriate")
        failures = [
            str(x) for x in (data.get("critical_failures") or [])
            if not any(t in str(x).lower() for t in _blocked_terms)
        ]
        explanation = str(data.get("explanation", "")).strip()
        if any(t in explanation.lower() for t in _blocked_terms):
            explanation = ""
        return FidelityReport(
            style_fidelity=str(data.get("style_fidelity", "UNKNOWN")).upper(),
            subject_fidelity=str(data.get("subject_fidelity", "UNKNOWN")).upper(),
            count_fidelity=str(data.get("count_fidelity", "UNKNOWN")).upper(),
            action_fidelity=str(data.get("action_fidelity", "UNKNOWN")).upper(),
            spatial_relationship_fidelity=str(data.get("spatial_relationship_fidelity", "UNKNOWN")).upper(),
            composition_fidelity=str(data.get("composition_fidelity", "UNKNOWN")).upper(),
            overall_prompt_fidelity="UNKNOWN" if not failures and any(t in low_raw for t in _blocked_terms) else str(data.get("overall_prompt_fidelity", "UNKNOWN")).upper(),
            critical_failures=failures,
            explanation=explanation,
        )
    except Exception as exc:
        return FidelityReport(explanation=f"Validation skipped: {exc}")
