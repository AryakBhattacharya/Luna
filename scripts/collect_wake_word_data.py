"""
Interactive Wake-Word Dataset Collection Utility for Luna

Collects real human positive and negative microphone recordings into:
  data/wake_word/
    raw/positive/<alias_slug>/<speaker_id>/
    raw/negative/<category>/<speaker_id>/
    processed/
    augmented/
    splits/
    metadata/recordings.jsonl
    reports/

Enforces mono 16 kHz PCM WAV storage, audio quality checks (clipping, silence,
DC offset, duration), and duplicate detection before accepting recordings.

Usage:
  python scripts/collect_wake_word_data.py
  python scripts/collect_wake_word_data.py --stats
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from typing import Dict, List, Optional, Tuple
import uuid

import numpy as np
import sounddevice as sd
import soundfile as sf

from audio.audio_capture import (
    TARGET_SAMPLE_RATE,
    resample_to_16k_mono,
    resolve_input_device,
)
from audio.wake_word_config import PRIMARY_ALIASES, WakeWordConfig, _slugify_phrase


NEGATIVE_CATEGORIES = [
    "conversation",
    "tv_video",
    "music",
    "ambient_noise",
    "hard_negatives",
]

DATASET_SUBDIRS = [
    "raw/positive",
    "raw/negative",
    "processed",
    "augmented",
    "splits",
    "metadata",
    "reports",
]


@dataclass
class RecordingMetadata:
    id: str
    kind: str  # "positive" | "negative"
    phrase: str
    slug: str
    speaker_id: str
    session_id: str
    sample_rate: int
    duration_sec: float
    conditions: str
    file_path: str
    sha256: str
    rms: float
    peak: float
    created_at: str


def ensure_dataset_structure(base_dir: Path = Path("data/wake_word")) -> Path:
    for sub in DATASET_SUBDIRS:
        (base_dir / sub).mkdir(parents=True, exist_ok=True)
    return base_dir


def compute_audio_sha256(audio_i16: np.ndarray) -> str:
    return hashlib.sha256(audio_i16.tobytes()).hexdigest()


def check_audio_quality(
    audio_f32: np.ndarray,
    sample_rate: int = TARGET_SAMPLE_RATE,
    kind: str = "positive",
    existing_hashes: Optional[set[str]] = None,
) -> Tuple[bool, str, Dict[str, float]]:
    """
    Validate recording quality before accepting into raw dataset.
    Rejects corrupted, clipped, dead/silent, DC-offset, or duplicate audio.
    """
    if audio_f32 is None or len(audio_f32) == 0:
        return False, "Empty or corrupted audio buffer.", {}

    arr = np.asarray(audio_f32, dtype=np.float32).reshape(-1)
    if not np.all(np.isfinite(arr)):
        return False, "Audio contains NaN or Inf values.", {}

    duration = len(arr) / float(max(1, sample_rate))
    min_dur = 0.4 if kind == "positive" else 1.0
    if duration < min_dur:
        return False, f"Recording too short ({duration:.2f}s < {min_dur:.2f}s).", {}

    dc_offset = float(np.abs(np.mean(arr)))
    if dc_offset > 0.15:
        return False, f"Excessive DC offset ({dc_offset:.3f}); check microphone hardware.", {}

    peak = float(np.max(np.abs(arr)))
    clip_ratio = float(np.mean(np.abs(arr) >= 0.985))
    if peak >= 0.995 or clip_ratio > 0.005:
        return False, f"Audio is clipped (peak={peak:.3f}, clipped={clip_ratio*100:.2f}%).", {}

    rms = float(np.sqrt(np.mean(arr ** 2)))
    if kind == "positive" and rms < 0.003:
        return False, f"Recording too quiet / silent (rms={rms:.5f}).", {}

    pcm_i16 = np.clip(arr * 32767.0, -32768.0, 32767.0).astype(np.int16)
    digest = compute_audio_sha256(pcm_i16)
    if existing_hashes and digest in existing_hashes:
        return False, "Duplicate recording detected (matching audio hash).", {}

    return True, "OK", {"duration_sec": duration, "rms": rms, "peak": peak, "dc_offset": dc_offset}


def load_metadata(base_dir: Path) -> List[RecordingMetadata]:
    meta_file = base_dir / "metadata" / "recordings.jsonl"
    if not meta_file.exists():
        return []
    records: List[RecordingMetadata] = []
    for line in meta_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(RecordingMetadata(**json.loads(line)))
        except Exception:
            continue
    return records


def save_metadata(base_dir: Path, records: List[RecordingMetadata]) -> None:
    meta_file = base_dir / "metadata" / "recordings.jsonl"
    meta_file.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(asdict(r)) for r in records]
    meta_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def record_clip(
    duration_sec: float,
    device: Optional[int] = None,
) -> np.ndarray:
    dev_idx, sr, ch = resolve_input_device(device)
    frames = int(round(duration_sec * sr))
    rec = sd.rec(frames, samplerate=sr, channels=ch, dtype="float32", device=dev_idx)
    sd.wait()
    return resample_to_16k_mono(rec, sr)


def save_recording(
    base_dir: Path,
    audio_f32: np.ndarray,
    kind: str,
    phrase: str,
    speaker_id: str,
    session_id: str,
    conditions: str = "normal",
    records: Optional[List[RecordingMetadata]] = None,
) -> Tuple[bool, str, Optional[RecordingMetadata]]:
    ensure_dataset_structure(base_dir)
    if records is None:
        records = load_metadata(base_dir)

    existing_hashes = {r.sha256 for r in records}
    ok, msg, stats = check_audio_quality(
        audio_f32,
        sample_rate=TARGET_SAMPLE_RATE,
        kind=kind,
        existing_hashes=existing_hashes,
    )
    if not ok:
        return False, msg, None

    slug = _slugify_phrase(phrase)
    spk = _slugify_phrase(speaker_id) or "speaker_unknown"
    rec_id = uuid.uuid4().hex[:10]
    rel_path = Path("raw") / kind / slug / spk / f"{session_id}_{rec_id}.wav"
    out_path = base_dir / rel_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    pcm_i16 = np.clip(audio_f32 * 32767.0, -32768.0, 32767.0).astype(np.int16)
    sf.write(str(out_path), pcm_i16, TARGET_SAMPLE_RATE, subtype="PCM_16")

    meta = RecordingMetadata(
        id=rec_id,
        kind=kind,
        phrase=phrase,
        slug=slug,
        speaker_id=spk,
        session_id=session_id,
        sample_rate=TARGET_SAMPLE_RATE,
        duration_sec=round(stats["duration_sec"], 3),
        conditions=conditions,
        file_path=rel_path.as_posix(),
        sha256=compute_audio_sha256(pcm_i16),
        rms=round(stats["rms"], 5),
        peak=round(stats["peak"], 5),
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    records.append(meta)
    save_metadata(base_dir, records)
    return True, f"Saved {rel_path.as_posix()} ({meta.duration_sec:.2f}s)", meta


def delete_recording(base_dir: Path, rec_id: str) -> bool:
    records = load_metadata(base_dir)
    kept: List[RecordingMetadata] = []
    removed = False
    for r in records:
        if r.id == rec_id:
            wav_path = base_dir / r.file_path
            if wav_path.exists():
                wav_path.unlink()
            removed = True
        else:
            kept.append(r)
    if removed:
        save_metadata(base_dir, kept)
    return removed


def summarize_dataset(base_dir: Path) -> Dict:
    records = load_metadata(base_dir)
    pos = [r for r in records if r.kind == "positive"]
    neg = [r for r in records if r.kind == "negative"]
    by_phrase: Dict[str, int] = {}
    for r in pos:
        by_phrase[r.phrase] = by_phrase.get(r.phrase, 0) + 1
    by_neg_cat: Dict[str, float] = {}
    for r in neg:
        by_neg_cat[r.phrase] = round(by_neg_cat.get(r.phrase, 0.0) + r.duration_sec, 2)
    speakers = sorted({r.speaker_id for r in records})
    return {
        "total_recordings": len(records),
        "positive_count": len(pos),
        "negative_count": len(neg),
        "negative_total_sec": round(sum(r.duration_sec for r in neg), 2),
        "speakers": speakers,
        "speaker_count": len(speakers),
        "positive_by_phrase": by_phrase,
        "negative_sec_by_category": by_neg_cat,
    }


def interactive_loop(base_dir: Path, device: Optional[int] = None) -> None:
    ensure_dataset_structure(base_dir)
    cfg = WakeWordConfig()
    cfg.ensure_default_aliases()
    all_phrases = [a.phrase for a in cfg.aliases]

    speaker_id = input("Anonymous Speaker ID (e.g. spk01): ").strip() or "spk01"
    session_id = datetime.now().strftime("sess_%Y%m%d_%H%M%S")
    conditions = input("Recording conditions (e.g. quiet_desk, noisy_tv, far_2m): ").strip() or "quiet_desk"

    while True:
        print("\n=== Luna Wake-Word Data Collector ===")
        print(f"Speaker: {speaker_id} | Session: {session_id} | Conditions: {conditions}")
        print("1. Record POSITIVE wake phrase")
        print("2. Record NEGATIVE sample (speech / TV / music / noise / hard-neg)")
        print("3. View dataset summary & counts")
        print("4. Review / delete recent recordings")
        print("5. Change speaker / session / conditions")
        print("0. Exit")
        choice = input("Select: ").strip()

        if choice == "0":
            break
        elif choice == "1":
            print("\nPrimary phrases:")
            for i, p in enumerate(PRIMARY_ALIASES, 1):
                print(f"  {i}. {p}")
            print("Additional aliases:")
            extra = [p for p in all_phrases if p not in PRIMARY_ALIASES]
            for j, p in enumerate(extra, len(PRIMARY_ALIASES) + 1):
                print(f"  {j}. {p}")
            ordered = PRIMARY_ALIASES + extra
            idx_str = input("Phrase number: ").strip()
            if not idx_str.isdigit() or not (1 <= int(idx_str) <= len(ordered)):
                print("Invalid selection.")
                continue
            phrase = ordered[int(idx_str) - 1]
            dur = float(input("Clip duration seconds [2.0]: ").strip() or "2.0")
            count = int(input("How many takes [5]: ").strip() or "5")
            for k in range(1, count + 1):
                input(f"Take {k}/{count} for '{phrase}' — press Enter and speak...")
                audio = record_clip(dur, device=device)
                ok, msg, _ = save_recording(
                    base_dir, audio, "positive", phrase, speaker_id, session_id, conditions
                )
                print(f"  {'[OK]' if ok else '[REJECTED]'} {msg}")
        elif choice == "2":
            for i, cat in enumerate(NEGATIVE_CATEGORIES, 1):
                print(f"  {i}. {cat}")
            idx_str = input("Category number: ").strip()
            if not idx_str.isdigit() or not (1 <= int(idx_str) <= len(NEGATIVE_CATEGORIES)):
                print("Invalid selection.")
                continue
            cat = NEGATIVE_CATEGORIES[int(idx_str) - 1]
            dur = float(input("Clip duration seconds [10.0]: ").strip() or "10.0")
            input(f"Press Enter to record {dur:.1f}s of '{cat}'...")
            audio = record_clip(dur, device=device)
            ok, msg, _ = save_recording(
                base_dir, audio, "negative", cat, speaker_id, session_id, conditions
            )
            print(f"  {'[OK]' if ok else '[REJECTED]'} {msg}")
        elif choice == "3":
            print(json.dumps(summarize_dataset(base_dir), indent=2))
        elif choice == "4":
            recs = load_metadata(base_dir)[-15:]
            for r in recs:
                print(f"  [{r.id}] {r.kind:8s} | {r.phrase:14s} | {r.speaker_id} | {r.duration_sec:.2f}s | {r.file_path}")
            del_id = input("Enter ID to delete (or Enter to cancel): ").strip()
            if del_id:
                print("Deleted." if delete_recording(base_dir, del_id) else "ID not found.")
        elif choice == "5":
            speaker_id = input(f"Speaker ID [{speaker_id}]: ").strip() or speaker_id
            session_id = datetime.now().strftime("sess_%Y%m%d_%H%M%S")
            conditions = input(f"Conditions [{conditions}]: ").strip() or conditions


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive Luna wake-word dataset collector.")
    parser.add_argument("--dataset-dir", type=Path, default=Path("data/wake_word"))
    parser.add_argument("--device", type=int, default=None)
    parser.add_argument("--stats", action="store_true", help="Print dataset statistics and exit.")
    args = parser.parse_args()

    ensure_dataset_structure(args.dataset_dir)
    if args.stats:
        print(json.dumps(summarize_dataset(args.dataset_dir), indent=2))
        return
    interactive_loop(args.dataset_dir, device=args.device)


if __name__ == "__main__":
    main()
