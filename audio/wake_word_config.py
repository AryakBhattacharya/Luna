from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from utils.paths import app_data_path, get_config_path, resource_path


PRIMARY_ALIASES: List[str] = [
    "Hey Luna",
    "Hey Babe",
    "Hey Bro",
    "Luna",
    "Babe",
    "Bro",
]

ADDITIONAL_ALIASES: List[str] = [
    "Hello Luna",
    "Hi Luna",
    "Okay Luna",
    "Hello Babe",
    "Hi Babe",
    "Okay Babe",
    "Hello Bro",
    "Hi Bro",
    "Okay Bro",
]

DEFAULT_SHERPA_MODEL_DIR = "models/sherpa_kws"
DEFAULT_WAKE_WORD_CONFIG_REL = "config/wake_word_config.json"

STATUS_READY = "Ready"
STATUS_INITIALIZING = "Initializing"
STATUS_MODEL_REQUIRED = "Model required"
STATUS_UNSUPPORTED = "Unsupported phrase"
STATUS_TESTING = "Testing"
STATUS_ERROR = "Error"


def normalize_phrase(phrase: str) -> str:
    """Normalize whitespace for wake-phrase comparison."""
    return re.sub(r"\s+", " ", (phrase or "").strip())


def _phrase_key(phrase: str) -> str:
    return normalize_phrase(phrase).lower()


def _slugify_phrase(phrase: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _phrase_key(phrase)).strip("_")


def resolve_sherpa_model_dir(model_dir: str = DEFAULT_SHERPA_MODEL_DIR) -> Optional[Path]:
    p = Path(model_dir)
    if p.is_absolute() and p.exists():
        return p
    res = resource_path(model_dir)
    if res.exists():
        return res
    local = Path(model_dir)
    return local if local.exists() else None


def check_sherpa_phrase_support(
    phrase: str,
    model_dir: str = DEFAULT_SHERPA_MODEL_DIR,
) -> Tuple[bool, str, str]:
    """
    Validate whether `phrase` can be BPE-tokenized into the sherpa-onnx
    model's `tokens.txt` vocabulary.
    Returns `(is_supported, tokenized_line, status)`.
    """
    norm = normalize_phrase(phrase)
    if not norm:
        return False, "", STATUS_UNSUPPORTED
    mdir = resolve_sherpa_model_dir(model_dir)
    if mdir is None:
        return False, "", STATUS_MODEL_REQUIRED
    bpe_path = mdir / "bpe.model"
    tok_path = mdir / "tokens.txt"
    if not bpe_path.exists() or not tok_path.exists():
        return False, "", STATUS_MODEL_REQUIRED

    try:
        import sentencepiece as spm

        sp = spm.SentencePieceProcessor(model_file=str(bpe_path))
        vocab = {
            line.split()[0]
            for line in tok_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        pieces = sp.encode(norm.upper(), out_type=str)
        if not pieces or any(t not in vocab for t in pieces):
            return False, "", STATUS_UNSUPPORTED
        return True, " ".join(pieces), STATUS_READY
    except Exception:
        return False, "", STATUS_ERROR


@dataclass
class WakeWordAliasConfig:
    phrase: str
    enabled: bool = True
    is_primary: bool = False
    sensitivity: float = 0.25  # sherpa-onnx acoustic threshold (lower = more sensitive)
    boost: float = 1.8
    model_path: str = ""
    model_class: str = ""
    model_validated: bool = False
    source: str = "primary"  # "primary" | "variation" | "custom"

    def slug(self) -> str:
        return _slugify_phrase(self.phrase)

    def is_single_word(self) -> bool:
        return len(normalize_phrase(self.phrase).split()) <= 1

    def resolved_model_path(self) -> Optional[Path]:
        if not self.model_path:
            return None
        p = Path(self.model_path)
        if p.is_absolute():
            return p if p.exists() else None
        candidate = get_config_path(self.model_path)
        if candidate.exists():
            return candidate
        local = Path(self.model_path)
        return local if local.exists() else None

    def status_label(self, engine: str = "sherpa_onnx", sherpa_model_dir: str = DEFAULT_SHERPA_MODEL_DIR) -> str:
        if engine == "sherpa_onnx":
            ok, _, status = check_sherpa_phrase_support(self.phrase, sherpa_model_dir)
            return status if ok else status
        if self.model_validated and self.resolved_model_path() is not None:
            return STATUS_READY
        return STATUS_MODEL_REQUIRED

    def is_ready(self, engine: str = "sherpa_onnx", sherpa_model_dir: str = DEFAULT_SHERPA_MODEL_DIR) -> bool:
        return self.status_label(engine=engine, sherpa_model_dir=sherpa_model_dir) == STATUS_READY


@dataclass
class WakeWordConfig:
    enabled: bool = True
    auto_start: bool = True
    engine: str = "sherpa_onnx"  # "sherpa_onnx" | "openwakeword"
    sherpa_model_dir: str = DEFAULT_SHERPA_MODEL_DIR
    primary_phrase: str = "Hey Luna"
    mic_device: Optional[int] = None
    sample_rate: int = 16000
    pre_roll_sec: float = 1.5
    post_wake_tail_sec: float = 0.35
    initial_threshold: float = 0.25
    verification_enabled: bool = True
    verification_threshold: float = 0.55
    detection_timeout_sec: float = 1.5
    min_detection_duration_ms: int = 80
    cooldown_sec: float = 1.5
    vad_energy_floor: float = 0.005
    vad_prob_threshold: float = 0.35
    aliases: List[WakeWordAliasConfig] = field(default_factory=list)

    def ensure_default_aliases(self) -> None:
        """
        Populate the 6 primary phrases and 9 additional configurable aliases.
        Two-word primary aliases ('Hey Luna', 'Hey Babe', 'Hey Bro') are enabled
        by default; single-word aliases ('Luna', 'Babe', 'Bro') default to disabled
        due to measured 53.5 FA/hr on similar-sounding words, but remain user-toggleable.
        """
        existing: Dict[str, WakeWordAliasConfig] = {
            _phrase_key(a.phrase): a for a in self.aliases if normalize_phrase(a.phrase)
        }
        ordered: List[WakeWordAliasConfig] = []
        seen: set[str] = set()

        for p in PRIMARY_ALIASES:
            k = _phrase_key(p)
            seen.add(k)
            is_single = len(p.split()) == 1
            if k in existing:
                alias = existing[k]
                alias.source = "primary"
                alias.is_primary = (_phrase_key(self.primary_phrase) == k)
                ordered.append(alias)
            else:
                ordered.append(
                    WakeWordAliasConfig(
                        phrase=p,
                        enabled=not is_single,
                        is_primary=(_phrase_key(self.primary_phrase) == k),
                        sensitivity=0.35 if is_single else 0.25,
                        boost=1.2 if is_single else 1.8,
                        source="primary",
                    )
                )

        for p in ADDITIONAL_ALIASES:
            k = _phrase_key(p)
            if k in seen:
                continue
            seen.add(k)
            if k in existing:
                alias = existing[k]
                alias.source = "variation"
                alias.is_primary = (_phrase_key(self.primary_phrase) == k)
                ordered.append(alias)
            else:
                ordered.append(
                    WakeWordAliasConfig(
                        phrase=p,
                        enabled=False,
                        is_primary=(_phrase_key(self.primary_phrase) == k),
                        sensitivity=0.25,
                        boost=1.8,
                        source="variation",
                    )
                )

        for k, alias in existing.items():
            if k not in seen:
                seen.add(k)
                alias.source = "custom"
                alias.is_primary = (_phrase_key(self.primary_phrase) == k)
                ordered.append(alias)

        self.aliases = ordered

    def get_alias(self, phrase: str) -> Optional[WakeWordAliasConfig]:
        key = _phrase_key(phrase)
        for a in self.aliases:
            if _phrase_key(a.phrase) == key:
                return a
        return None

    def add_alias(
        self,
        phrase: str,
        enabled: bool = True,
        sensitivity: Optional[float] = None,
        source: str = "custom",
    ) -> Tuple[bool, str]:
        norm = normalize_phrase(phrase)
        if not norm:
            return False, "Wake phrase cannot be empty."
        if self.get_alias(norm) is not None:
            return False, f"Alias '{norm}' already exists."
        is_single = len(norm.split()) == 1
        self.aliases.append(
            WakeWordAliasConfig(
                phrase=norm,
                enabled=bool(enabled),
                is_primary=(_phrase_key(self.primary_phrase) == _phrase_key(norm)),
                sensitivity=float(sensitivity if sensitivity is not None else (0.35 if is_single else self.initial_threshold)),
                boost=1.2 if is_single else 1.8,
                model_class=_slugify_phrase(norm),
                source=source,
            )
        )
        return True, f"Added alias '{norm}'."

    def remove_alias(self, phrase: str) -> bool:
        key = _phrase_key(phrase)
        before = len(self.aliases)
        self.aliases = [a for a in self.aliases if _phrase_key(a.phrase) != key]
        if _phrase_key(self.primary_phrase) == key and self.aliases:
            self.set_primary_phrase(self.aliases[0].phrase)
        return len(self.aliases) < before

    def set_primary_phrase(self, phrase: str) -> None:
        norm = normalize_phrase(phrase)
        if not norm:
            return
        self.primary_phrase = norm
        key = _phrase_key(norm)
        for a in self.aliases:
            a.is_primary = (_phrase_key(a.phrase) == key)

    def get_activatable_aliases(self) -> List[WakeWordAliasConfig]:
        return [
            a
            for a in self.aliases
            if a.enabled and a.is_ready(engine=self.engine, sherpa_model_dir=self.sherpa_model_dir)
        ]

    def to_dict(self) -> dict:
        self.ensure_default_aliases()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "WakeWordConfig":
        raw = dict(data or {})
        raw_aliases = raw.pop("aliases", []) or []
        aliases: List[WakeWordAliasConfig] = []
        for item in raw_aliases:
            if isinstance(item, dict) and normalize_phrase(item.get("phrase", "")):
                aliases.append(
                    WakeWordAliasConfig(
                        phrase=normalize_phrase(item["phrase"]),
                        enabled=bool(item.get("enabled", True)),
                        is_primary=bool(item.get("is_primary", False)),
                        sensitivity=float(item.get("sensitivity", raw.get("initial_threshold", 0.25))),
                        boost=float(item.get("boost", 1.8)),
                        model_path=str(item.get("model_path", "")),
                        model_class=str(item.get("model_class", "")),
                        model_validated=bool(item.get("model_validated", False)),
                        source=str(item.get("source", "custom")),
                    )
                )

        valid_fields = {f for f in cls.__dataclass_fields__ if f != "aliases"}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered, aliases=aliases)
        cfg.ensure_default_aliases()
        return cfg


def load_wake_word_config(config_path: Optional[Path] = None) -> WakeWordConfig:
    path = config_path or get_config_path(DEFAULT_WAKE_WORD_CONFIG_REL)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return WakeWordConfig.from_dict(data)
        except Exception:
            pass
    cfg = WakeWordConfig()
    cfg.ensure_default_aliases()
    return cfg


def save_wake_word_config(cfg: WakeWordConfig, config_path: Optional[Path] = None) -> Path:
    path = config_path or app_data_path(DEFAULT_WAKE_WORD_CONFIG_REL)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path
