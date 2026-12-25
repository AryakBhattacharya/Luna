"""
Luna Wake-Word Dataset Preparation, Training, Benchmarking & Deployment Pipeline

Supports:
  - Preprocessing raw recordings into mono 16 kHz PCM WAVs (silence trim, normalize,
    quality check, SHA-256 deduplication) -> data/wake_word/processed/
  - Strict speaker-independent train / val / test splitting BEFORE augmentation
    -> data/wake_word/splits/
  - Post-split training augmentation (noise, RIR/reverb, gain, pitch, speed, SNR)
  - Approach A (Multi-Class ONNX) vs Approach B (Per-Alias Binary ONNX) benchmark
    measuring Precision, Recall, F1, FAR, FRR, False Activations/Hour, Latency,
    CPU %, Memory MB, and Model Size KB
  - Strict validation gating before deploying 'Validated – Ready' models

Usage:
  python scripts/train_wake_word.py --dataset-dir data/wake_word --output-dir models/wake_word
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import onnxruntime as ort
import psutil
from scipy.signal import fftconvolve, resample_poly
import soundfile as sf
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, TensorDataset

from audio.audio_capture import TARGET_SAMPLE_RATE, resample_to_16k_mono
from audio.wake_word_config import (
    MODEL_STATUS_FAILED,
    MODEL_STATUS_TRAINED_UNVALIDATED,
    MODEL_STATUS_VALIDATED,
    _slugify_phrase,
    load_wake_word_config,
    save_wake_word_config,
)


PRECISION_TARGET = 0.98
RECALL_TARGET = 0.95
FA_PER_HOUR_TARGET = 0.1
MIN_NEGATIVE_TEST_SEC = 60.0  # Require meaningful negative duration before marking Validated – Ready


@dataclass
class AudioSample:
    path: Path
    label: str  # "background" or alias slug
    speaker_id: str
    session_id: str = "default"
    duration_sec: float = 0.0
    is_synthetic: bool = False
    voice_id: str = ""
    sha256: str = ""


def load_wav_16k_mono(path: Path) -> np.ndarray:
    audio, sr = sf.read(str(path), dtype="float32", always_2d=False)
    return resample_to_16k_mono(audio, int(sr))


def trim_silence(audio: np.ndarray, threshold: float = 0.008, pad_samples: int = 1600) -> np.ndarray:
    if len(audio) == 0:
        return audio
    idx = np.where(np.abs(audio) >= threshold)[0]
    if len(idx) == 0:
        return audio
    start = max(0, int(idx[0]) - pad_samples)
    end = min(len(audio), int(idx[-1]) + pad_samples + 1)
    return audio[start:end]


def normalize_audio(audio: np.ndarray, target_peak: float = 0.85) -> np.ndarray:
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if peak < 1e-6:
        return audio.astype(np.float32)
    return (audio * (target_peak / peak)).astype(np.float32)


def _audio_sha256(audio_f32: np.ndarray) -> str:
    pcm = np.clip(audio_f32 * 32767.0, -32768.0, 32767.0).astype(np.int16)
    return hashlib.sha256(pcm.tobytes()).hexdigest()


def preprocess_dataset(dataset_dir: Path) -> Tuple[List[AudioSample], Dict]:
    """
    Discover raw recordings (plus optional synthetic), preprocess to mono 16 kHz PCM
    in data/wake_word/processed/, deduplicate, and return clean AudioSamples + stats.
    """
    proc_dir = dataset_dir / "processed"
    proc_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = dataset_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    raw_candidates: List[Tuple[Path, str, str, str, bool, str]] = []

    pos_root = dataset_dir / "raw" / "positive"
    if pos_root.exists():
        for label_dir in sorted(pos_root.iterdir()):
            if not label_dir.is_dir():
                continue
            label = _slugify_phrase(label_dir.name)
            for spk_dir in sorted(label_dir.iterdir()):
                if not spk_dir.is_dir():
                    continue
                for wav in sorted(spk_dir.glob("*.wav")):
                    sess = wav.stem.split("_")[0] if "_" in wav.stem else "sess0"
                    raw_candidates.append((wav, label, spk_dir.name, sess, False, ""))

    neg_root = dataset_dir / "raw" / "negative"
    if neg_root.exists():
        for cat_dir in sorted(neg_root.iterdir()):
            if not cat_dir.is_dir():
                continue
            for spk_dir in sorted(cat_dir.iterdir()):
                if not spk_dir.is_dir():
                    continue
                for wav in sorted(spk_dir.glob("*.wav")):
                    sess = wav.stem.split("_")[0] if "_" in wav.stem else "sess0"
                    raw_candidates.append((wav, "background", spk_dir.name, sess, False, ""))

    # Backward-compatible discovery for datasets organized as real/ or hard_negatives/
    real_dir = dataset_dir / "real"
    if real_dir.exists():
        for label_dir in sorted(real_dir.iterdir()):
            if not label_dir.is_dir():
                continue
            label = _slugify_phrase(label_dir.name)
            for spk_dir in sorted(label_dir.iterdir()):
                if not spk_dir.is_dir():
                    continue
                for wav in sorted(spk_dir.glob("*.wav")):
                    raw_candidates.append((wav, label, spk_dir.name, "sess0", False, ""))

    hn_dir = dataset_dir / "hard_negatives"
    if hn_dir.exists():
        for wav in sorted(hn_dir.rglob("*.wav")):
            raw_candidates.append((wav, "background", wav.parent.name, "sess0", False, ""))

    synth_dir = dataset_dir / "synthetic"
    if synth_dir.exists():
        for label_dir in sorted(synth_dir.iterdir()):
            if not label_dir.is_dir():
                continue
            label = _slugify_phrase(label_dir.name)
            for wav in sorted(label_dir.glob("*.wav")):
                voice_id = wav.stem.split("_")[0]
                raw_candidates.append((wav, label, "synthetic_tts", "synth", True, voice_id))

    seen_hashes: set[str] = set()
    samples: List[AudioSample] = []
    rejected_duplicates = 0
    rejected_quality = 0

    for src_path, label, spk, sess, is_synth, voice_id in raw_candidates:
        try:
            audio = load_wav_16k_mono(src_path)
        except Exception:
            rejected_quality += 1
            continue
        if len(audio) < int(0.35 * TARGET_SAMPLE_RATE):
            rejected_quality += 1
            continue
        if label != "background":
            audio = trim_silence(audio)
        audio = normalize_audio(audio)
        digest = _audio_sha256(audio)
        if digest in seen_hashes:
            rejected_duplicates += 1
            continue
        seen_hashes.add(digest)

        out_wav = proc_dir / label / spk / src_path.name
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        pcm_i16 = np.clip(audio * 32767.0, -32768.0, 32767.0).astype(np.int16)
        sf.write(str(out_wav), pcm_i16, TARGET_SAMPLE_RATE, subtype="PCM_16")

        dur = len(audio) / float(TARGET_SAMPLE_RATE)
        samples.append(
            AudioSample(
                path=out_wav,
                label=label,
                speaker_id=spk,
                session_id=sess,
                duration_sec=round(dur, 3),
                is_synthetic=is_synth,
                voice_id=voice_id,
                sha256=digest,
            )
        )

    pos = [s for s in samples if s.label != "background"]
    neg = [s for s in samples if s.label == "background"]
    by_phrase: Dict[str, int] = {}
    for s in pos:
        by_phrase[s.label] = by_phrase.get(s.label, 0) + 1

    real_speakers = sorted({s.speaker_id for s in samples if not s.is_synthetic})
    stats = {
        "total_positive": len(pos),
        "total_negative": len(neg),
        "negative_duration_sec": round(sum(s.duration_sec for s in neg), 2),
        "real_speaker_count": len(real_speakers),
        "real_speakers": real_speakers,
        "synthetic_count": sum(1 for s in samples if s.is_synthetic),
        "recordings_per_phrase": by_phrase,
        "rejected_duplicates": rejected_duplicates,
        "rejected_quality": rejected_quality,
    }
    (reports_dir / "dataset_stats.json").write_text(
        json.dumps(stats, indent=2) + "\n", encoding="utf-8"
    )
    return samples, stats


def split_by_speaker(
    samples: List[AudioSample],
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
    splits_dir: Optional[Path] = None,
) -> Tuple[List[AudioSample], List[AudioSample], List[AudioSample]]:
    """
    Strict speaker-independent split performed BEFORE any augmentation.
    Synthetic samples are placed ONLY in train.
    """
    rng = random.Random(seed)
    real_speakers = sorted({s.speaker_id for s in samples if not s.is_synthetic})
    rng.shuffle(real_speakers)

    n_test = max(1, int(round(len(real_speakers) * test_ratio))) if len(real_speakers) >= 3 else 0
    n_val = max(1, int(round(len(real_speakers) * val_ratio))) if len(real_speakers) >= 3 else 0
    test_spk = set(real_speakers[:n_test])
    val_spk = set(real_speakers[n_test : n_test + n_val])

    train, val, test = [], [], []
    for s in samples:
        if s.is_synthetic:
            train.append(s)
        elif s.speaker_id in test_spk:
            test.append(s)
        elif s.speaker_id in val_spk:
            val.append(s)
        else:
            train.append(s)

    if splits_dir is not None:
        splits_dir.mkdir(parents=True, exist_ok=True)
        for name, subset in (("train", train), ("val", val), ("test", test)):
            payload = [
                {**asdict(x), "path": x.path.as_posix()} for x in subset
            ]
            (splits_dir / f"{name}.json").write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
    return train, val, test


def augment_audio(
    audio: np.ndarray,
    noise_clips: List[np.ndarray],
    rir_clips: List[np.ndarray],
    rng: random.Random,
) -> np.ndarray:
    out = audio.copy()

    # 1. Speed perturbation (0.92x .. 1.08x)
    if rng.random() < 0.55:
        factor = rng.uniform(0.92, 1.08)
        new_len = max(1600, int(round(len(out) / factor)))
        out = resample_poly(out, new_len, len(out)).astype(np.float32)

    # 2. Pitch variation (-2 .. +2 semitones) if librosa is available
    if rng.random() < 0.35:
        try:
            import librosa
            steps = rng.uniform(-2.0, 2.0)
            out = librosa.effects.pitch_shift(out, sr=TARGET_SAMPLE_RATE, n_steps=steps).astype(np.float32)
        except Exception:
            pass

    # 3. Room Impulse Response (RIR) or synthetic reverberation
    if rir_clips and rng.random() < 0.5:
        rir = rng.choice(rir_clips)
        if len(rir) > 0:
            rir_norm = rir / max(1e-6, float(np.max(np.abs(rir))))
            out = fftconvolve(out, rir_norm, mode="full")[: len(out)].astype(np.float32)
    elif rng.random() < 0.35:
        delay = rng.randint(160, 640)
        decay = rng.uniform(0.12, 0.28)
        if len(out) > delay:
            reverb = np.zeros_like(out)
            reverb[delay:] = out[:-delay] * decay
            out = out + reverb

    # 4. Gain / distance variation
    out = out * rng.uniform(0.25, 1.15)

    # 5. Background noise mixing at 5..25 dB SNR
    if noise_clips and rng.random() < 0.75:
        noise = rng.choice(noise_clips)
        if len(noise) >= len(out):
            start = rng.randint(0, len(noise) - len(out))
            n_seg = noise[start : start + len(out)]
        else:
            reps = int(np.ceil(len(out) / max(1, len(noise))))
            n_seg = np.tile(noise, reps)[: len(out)]
        sig_rms = float(np.sqrt(np.mean(out ** 2))) + 1e-6
        noise_rms = float(np.sqrt(np.mean(n_seg ** 2))) + 1e-6
        snr_db = rng.uniform(5.0, 25.0)
        target_noise_rms = sig_rms / (10.0 ** (snr_db / 20.0))
        out = out + n_seg * (target_noise_rms / noise_rms)

    peak = float(np.max(np.abs(out)))
    if peak > 0.99:
        out = out * (0.99 / peak)
    return out.astype(np.float32)


def extract_embedding_windows(audio_f32: np.ndarray, af) -> np.ndarray:
    af.reset()
    min_len = int(1.5 * TARGET_SAMPLE_RATE)
    if len(audio_f32) < min_len:
        pad = np.zeros(min_len - len(audio_f32), dtype=np.float32)
        audio_f32 = np.concatenate([pad, audio_f32])

    pcm_i16 = np.clip(audio_f32 * 32767.0, -32768.0, 32767.0).astype(np.int16)
    windows: List[np.ndarray] = []
    step = 1280
    for pos in range(0, len(pcm_i16) - step + 1, step):
        af(pcm_i16[pos : pos + step])
        feat = af.get_features(16)
        windows.append(feat[0].astype(np.float32))
    if not windows:
        return np.empty((0, 16, 96), dtype=np.float32)
    return np.stack(windows, axis=0)


class EmbeddingKWSClassifier(nn.Module):
    """Lightweight MLP classifier over openWakeWord (16, 96) speech embeddings."""

    def __init__(self, num_classes: int, hidden_dim: int = 128):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(16 * 96, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.ReLU(),
            nn.Dropout(0.25),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Linear(hidden_dim // 2, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.dim() == 3:
            x = x.reshape(x.size(0), -1)
        return self.net(x)


def export_onnx_classifier(
    model: nn.Module,
    out_path: Path,
    classes: List[str],
    wrap_softmax: bool = True,
) -> None:
    model.eval()
    if wrap_softmax:
        class _ProbWrapper(nn.Module):
            def __init__(self, inner: nn.Module, is_binary: bool):
                super().__init__()
                self.inner = inner
                self.is_binary = is_binary

            def forward(self, x: torch.Tensor) -> torch.Tensor:
                logits = self.inner(x)
                return torch.sigmoid(logits) if self.is_binary else torch.softmax(logits, dim=-1)

        export_mod = _ProbWrapper(model, is_binary=(len(classes) == 1))
    else:
        export_mod = model

    dummy = torch.randn(1, 16, 96, dtype=torch.float32)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        export_mod,
        dummy,
        str(out_path),
        input_names=["input"],
        output_names=["output"],
        opset_version=14,
        dynamo=False,
    )
    manifest = out_path.with_suffix(".json")
    manifest.write_text(json.dumps({"classes": classes}, indent=2) + "\n", encoding="utf-8")


def _binary_metrics(
    probs: np.ndarray,
    y_true: np.ndarray,
    threshold: float,
    neg_hours: float,
) -> Dict[str, float]:
    pred = probs >= threshold
    tp = int(np.sum(pred & y_true))
    fp = int(np.sum(pred & (~y_true)))
    fn = int(np.sum((~pred) & y_true))
    tn = int(np.sum((~pred) & (~y_true)))
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    far = fp / max(1, fp + tn)
    frr = fn / max(1, tp + fn)
    fa_per_hr = (fp / neg_hours) if neg_hours > 0 else float("inf")
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "far": round(far, 4),
        "frr": round(frr, 4),
        "false_activations_per_hour": round(fa_per_hr, 4) if np.isfinite(fa_per_hr) else -1.0,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }


def _benchmark_onnx_runtime(onnx_path: Path, x_sample: np.ndarray) -> Dict[str, float]:
    proc = psutil.Process(os.getpid())
    rss_before = proc.memory_info().rss / (1024 * 1024)
    proc.cpu_percent(interval=None)
    sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    batch = x_sample[:1].astype(np.float32)
    latencies = []
    for _ in range(50):
        t0 = time.perf_counter()
        sess.run(None, {in_name: batch})
        latencies.append((time.perf_counter() - t0) * 1000.0)
    cpu_pct = proc.cpu_percent(interval=None)
    rss_after = proc.memory_info().rss / (1024 * 1024)
    return {
        "avg_latency_ms": round(float(np.mean(latencies)), 3),
        "p95_latency_ms": round(float(np.percentile(latencies, 95)), 3),
        "cpu_percent": round(float(cpu_pct), 2),
        "memory_delta_mb": round(float(max(0.0, rss_after - rss_before)), 2),
        "model_size_kb": round(onnx_path.stat().st_size / 1024.0, 2),
    }


def train_and_benchmark(
    dataset_dir: Path,
    output_dir: Path,
    epochs: int = 25,
    seed: int = 42,
    deploy_to_config: bool = False,
) -> Dict:
    from openwakeword.utils import AudioFeatures

    samples, stats = preprocess_dataset(dataset_dir)
    if not samples:
        raise RuntimeError(
            f"No valid audio samples found in {dataset_dir}. "
            "Run scripts/collect_wake_word_data.py first."
        )

    train_s, val_s, test_s = split_by_speaker(
        samples, seed=seed, splits_dir=dataset_dir / "splits"
    )
    if not test_s:
        raise RuntimeError(
            "Need at least 3 distinct real speakers for a speaker-independent train/val/test split."
        )

    noise_dir = dataset_dir / "noise"
    rir_dir = dataset_dir / "rir"
    noise_clips = [load_wav_16k_mono(p) for p in noise_dir.glob("*.wav")] if noise_dir.exists() else []
    rir_clips = [load_wav_16k_mono(p) for p in rir_dir.glob("*.wav")] if rir_dir.exists() else []

    classes = ["background"] + sorted({s.label for s in samples if s.label != "background"})
    cls_to_idx = {c: i for i, c in enumerate(classes)}

    af = AudioFeatures(inference_framework="onnx", device="cpu")
    rng = random.Random(seed)

    def _featurize(split_samples: List[AudioSample], augment: bool) -> Tuple[np.ndarray, np.ndarray]:
        xs, ys = [], []
        for s in split_samples:
            wav = load_wav_16k_mono(s.path)
            copies = 3 if augment else 1
            for k in range(copies):
                cur = wav if k == 0 else augment_audio(wav, noise_clips, rir_clips, rng)
                wins = extract_embedding_windows(cur, af)
                if len(wins) == 0:
                    continue
                sel = wins if s.label == "background" else wins[-min(4, len(wins)) :]
                xs.append(sel)
                ys.append(np.full(len(sel), cls_to_idx[s.label], dtype=np.int64))
        return np.concatenate(xs, axis=0), np.concatenate(ys, axis=0)

    x_train, y_train = _featurize(train_s, augment=True)
    x_val, y_val = _featurize(val_s, augment=False)
    x_test, y_test = _featurize(test_s, augment=False)

    neg_test_sec = sum(s.duration_sec for s in test_s if s.label == "background")
    neg_test_hours = neg_test_sec / 3600.0

    # Approach A: Multi-Class Classifier
    mc_model = EmbeddingKWSClassifier(num_classes=len(classes))
    opt = torch.optim.AdamW(mc_model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_fn = nn.CrossEntropyLoss()
    loader = DataLoader(
        TensorDataset(torch.from_numpy(x_train), torch.from_numpy(y_train)),
        batch_size=64,
        shuffle=True,
    )
    mc_model.train()
    for _ in range(epochs):
        for bx, by in loader:
            opt.zero_grad()
            loss = loss_fn(mc_model(bx), by)
            loss.backward()
            opt.step()

    mc_model.eval()
    with torch.no_grad():
        mc_test_probs = torch.softmax(mc_model(torch.from_numpy(x_test)), dim=-1).numpy()
    mc_onnx = output_dir / "luna_multiclass.onnx"
    export_onnx_classifier(mc_model, mc_onnx, classes, wrap_softmax=True)
    mc_perf = _benchmark_onnx_runtime(mc_onnx, x_test)

    # Approach B: Individual Binary Classifiers
    comparison: Dict[str, Dict] = {}
    for cls_idx, cls_name in enumerate(classes):
        if cls_name == "background":
            continue
        bin_model = EmbeddingKWSClassifier(num_classes=1)
        b_opt = torch.optim.AdamW(bin_model.parameters(), lr=1e-3, weight_decay=1e-4)
        b_loss = nn.BCEWithLogitsLoss()
        y_bin_train = (y_train == cls_idx).astype(np.float32)[:, None]
        b_loader = DataLoader(
            TensorDataset(torch.from_numpy(x_train), torch.from_numpy(y_bin_train)),
            batch_size=64,
            shuffle=True,
        )
        bin_model.train()
        for _ in range(epochs):
            for bx, by in b_loader:
                b_opt.zero_grad()
                loss = b_loss(bin_model(bx), by)
                loss.backward()
                b_opt.step()

        bin_model.eval()
        with torch.no_grad():
            b_probs = torch.sigmoid(bin_model(torch.from_numpy(x_test))).numpy().reshape(-1)
        bin_onnx = output_dir / "per_alias" / f"{cls_name}.onnx"
        export_onnx_classifier(bin_model, bin_onnx, [cls_name], wrap_softmax=True)
        bin_perf = _benchmark_onnx_runtime(bin_onnx, x_test)

        y_bin_test = (y_test == cls_idx)
        mc_metrics = _binary_metrics(mc_test_probs[:, cls_idx], y_bin_test, 0.55, neg_test_hours)
        bin_metrics = _binary_metrics(b_probs, y_bin_test, 0.55, neg_test_hours)

        passed = (
            neg_test_sec >= MIN_NEGATIVE_TEST_SEC
            and mc_metrics["precision"] >= PRECISION_TARGET
            and mc_metrics["recall"] >= RECALL_TARGET
            and 0.0 <= mc_metrics["false_activations_per_hour"] <= FA_PER_HOUR_TARGET
        )
        comparison[cls_name] = {
            "multiclass": mc_metrics,
            "binary": {**bin_metrics, **bin_perf},
            "validated_ready": passed,
        }

    version_tag = datetime.now(timezone.utc).strftime("v1.%Y%m%d.%H%M")
    report = {
        "version": version_tag,
        "dataset_stats": stats,
        "negative_test_duration_sec": round(neg_test_sec, 2),
        "multiclass_runtime": mc_perf,
        "per_alias_comparison": comparison,
    }
    report_path = output_dir / "validation_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if deploy_to_config:
        cfg = load_wake_word_config()
        for alias in cfg.aliases:
            slug = alias.slug()
            if slug in comparison:
                entry = comparison[slug]
                alias.model_path = mc_onnx.as_posix()
                alias.model_class = slug
                alias.model_version = version_tag
                alias.validation_metrics = entry["multiclass"]
                if entry["validated_ready"]:
                    alias.model_validated = True
                    alias.model_status = MODEL_STATUS_VALIDATED
                else:
                    alias.model_validated = False
                    alias.model_status = (
                        MODEL_STATUS_TRAINED_UNVALIDATED
                        if neg_test_sec < MIN_NEGATIVE_TEST_SEC
                        else MODEL_STATUS_FAILED
                    )
        save_wake_word_config(cfg)

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and benchmark Luna wake-word models.")
    parser.add_argument("--dataset-dir", type=Path, default=Path("data/wake_word"))
    parser.add_argument("--output-dir", type=Path, default=Path("models/wake_word"))
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--deploy", action="store_true", help="Update wake_word_config.json with statuses.")
    args = parser.parse_args()

    report = train_and_benchmark(
        args.dataset_dir,
        args.output_dir,
        epochs=args.epochs,
        seed=args.seed,
        deploy_to_config=args.deploy,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
