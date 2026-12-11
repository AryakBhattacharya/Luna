"""Timeline & duration distribution engine for Luna Video Studio."""

from dataclasses import dataclass
from services.voiceover_service import estimate_narration_duration


@dataclass
class TimelinePlan:
    total_duration: float
    target_duration: float
    transition_overlap: float
    exceeds_target: bool
    overflow_seconds: float
    recommended_tts_speed: float
    scene_durations: list[tuple[str, float, int]]  # (scene_id, duration_sec, frame_count)


def frames_for_duration(duration_sec: float, gen_fps: int = 16, snap_wan: bool = True) -> int:
    raw = max(9, int(round(duration_sec * max(1, gen_fps))))
    if not snap_wan:
        return raw
    return max(9, ((raw - 1) // 4) * 4 + 1)


def compute_timeline_plan(project, scenes: list) -> TimelinePlan:
    """
    Distribute scene durations & frame counts according to project.timeline_mode:
    - narration_first: each scene lasts at least its narration duration (+ 0.3s breath)
    - visual_first: distributes project.target_duration weighted by scene importance
    - automatic: balances narration minimum with remaining target_duration budget
    Accounts for transition overlap so final assembled duration matches target_duration.
    """
    if not scenes:
        return TimelinePlan(0.0, project.target_duration, 0.0, False, 0.0, 1.0, [])

    mode = getattr(project, "timeline_mode", "automatic") or "automatic"
    target = max(1.0, float(project.target_duration or 30.0))
    trans_type = getattr(project, "transition_type", "none") or "none"
    trans_dur = float(getattr(project, "transition_duration", 0.5) or 0.0) if trans_type != "none" else 0.0
    total_overlap = max(0.0, (len(scenes) - 1) * trans_dur)

    # Raw narration needs per scene
    vo_needs: list[float] = []
    weights: list[float] = []
    for s in scenes:
        if getattr(s, "narration_enabled", True) and (getattr(s, "voiceover_text", "") or "").strip():
            actual = float(getattr(s, "narration_duration", 0.0) or 0.0)
            est = estimate_narration_duration(s.voiceover_text, getattr(s, "narration_speed", 1.0) or 1.0)
            need = max(1.5, (actual if actual > 0 else est) + 0.25)
        else:
            need = 2.0
        vo_needs.append(need)
        weights.append(max(0.25, float(getattr(s, "importance", 1.0) or 1.0)))

    # Desired sum of individual scene durations so (sum - overlap) == target
    budget_sum = target + total_overlap
    sum_vo = sum(vo_needs)

    planned: list[float] = []
    if mode == "narration_first":
        planned = list(vo_needs)
    elif mode == "visual_first":
        total_w = sum(weights) or 1.0
        planned = [max(1.5, round(budget_sum * (w / total_w), 2)) for w in weights]
    else:
        # Automatic: guarantee narration minimum, distribute any surplus by importance
        if sum_vo <= budget_sum:
            surplus = budget_sum - sum_vo
            total_w = sum(weights) or 1.0
            planned = [round(vo + surplus * (w / total_w), 2) for vo, w in zip(vo_needs, weights)]
        else:
            planned = list(vo_needs)

    raw_sum = sum(planned)
    final_dur = round(max(0.5, raw_sum - total_overlap), 2)
    exceeds = final_dur > target + 0.25
    overflow = round(max(0.0, final_dur - target), 2)
    rec_speed = round(min(1.35, max(1.0, raw_sum / max(1.0, budget_sum))), 2) if exceeds else 1.0

    results: list[tuple[str, float, int]] = []
    for s, dur in zip(scenes, planned):
        gen_fps = int(getattr(s, "fps", 16) or 16)
        fc = frames_for_duration(dur, gen_fps=gen_fps, snap_wan=True)
        results.append((s.id, round(dur, 2), fc))

    return TimelinePlan(
        total_duration=final_dur,
        target_duration=target,
        transition_overlap=round(total_overlap, 2),
        exceeds_target=exceeds,
        overflow_seconds=overflow,
        recommended_tts_speed=rec_speed,
        scene_durations=results,
    )


def apply_timeline_plan(store, project, scenes: list) -> TimelinePlan:
    plan = compute_timeline_plan(project, scenes)
    for sid, dur, fc in plan.scene_durations:
        store.update_scene(sid, duration=dur, frame_count=fc)
    store.recalculate_timeline(project.id)
    return plan
