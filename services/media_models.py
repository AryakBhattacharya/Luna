"""Normalized media candidate models and extraction diagnostics for Luna."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from typing import Any, Optional


IMAGE_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/x-ms-bmp": ".bmp",
    "image/svg+xml": ".svg",
    "image/heic": ".heic",
    "image/heif": ".heif",
}

VIDEO_MIME_TO_EXT: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-m4v": ".m4v",
    "video/mp2t": ".ts",
    "application/vnd.apple.mpegurl": ".m3u8",
    "application/x-mpegurl": ".m3u8",
    "application/dash+xml": ".mpd",
}

STREAMING_EXTENSIONS = {".m3u8", ".mpd"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif", ".bmp", ".svg", ".heic", ".heif"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".m4v", ".ts", ".mkv", ".m3u8", ".mpd"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav"}


def make_media_id(url: str, media_type: str = "", index: Optional[int] = None) -> str:
    """Generate a deterministic short media_id from URL and optional index."""
    raw = f"{media_type}:{index if index is not None else ''}:{url}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:16]


@dataclass
class MediaCandidate:
    """Normalized representation of an image or video media candidate."""

    media_id: str
    media_type: str  # "image" | "video"
    url: str
    thumbnail_url: Optional[str] = None
    mime_type: Optional[str] = None
    extension: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    file_size: Optional[int] = None
    duration: Optional[float] = None
    resolution: Optional[str] = None
    source_platform: str = "Web"
    post_id: Optional[str] = None
    carousel_index: Optional[int] = None
    authentication_required: bool = False
    download_supported: bool = True
    extraction_method: Optional[str] = None
    http_headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if self.media_type not in ("image", "video"):
            self.media_type = "video" if self.media_type == "video" else "image"
        if not self.media_id and self.url:
            self.media_id = make_media_id(self.url, self.media_type, self.carousel_index)
        if not self.resolution and self.width and self.height:
            self.resolution = f"{self.width}x{self.height}"

    @property
    def is_video(self) -> bool:
        return self.media_type == "video"

    @property
    def thumb_url(self) -> str:
        if self.thumbnail_url:
            return self.thumbnail_url
        return "" if self.is_video else self.url

    @property
    def index(self) -> int:
        return self.carousel_index if self.carousel_index is not None else 1

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["is_video"] = self.is_video
        data["thumb_url"] = self.thumb_url
        data["index"] = self.index
        return data


@dataclass
class DiagnosticStage:
    """Single stage record in media extraction diagnostics (never stores secrets)."""

    stage: str
    method: str
    media_type: str = "mixed"
    candidate_count: int = 0
    mime_type: Optional[str] = None
    resolution: Optional[str] = None
    http_status: Optional[int] = None
    auth_status: str = "unknown"
    error: Optional[str] = None


@dataclass
class ExtractionDiagnostics:
    """Structured diagnostics for image and video extraction pipelines."""

    platform: str
    original_url: str
    resolved_url: str = ""
    auth_status: str = "none"
    authentication_required: bool = False
    image_candidates_count: int = 0
    video_candidates_count: int = 0
    failure_stage: Optional[str] = None
    error_message: str = ""
    stages: list[DiagnosticStage] = field(default_factory=list)

    def add_stage(
        self,
        stage: str,
        method: str,
        media_type: str = "mixed",
        candidate_count: int = 0,
        mime_type: Optional[str] = None,
        resolution: Optional[str] = None,
        http_status: Optional[int] = None,
        auth_status: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        self.stages.append(
            DiagnosticStage(
                stage=stage,
                method=method,
                media_type=media_type,
                candidate_count=candidate_count,
                mime_type=mime_type,
                resolution=resolution,
                http_status=http_status,
                auth_status=auth_status or self.auth_status,
                error=error,
            )
        )

    def finalize_counts(self, candidates: list[MediaCandidate]) -> None:
        self.image_candidates_count = sum(1 for c in candidates if c.media_type == "image")
        self.video_candidates_count = sum(1 for c in candidates if c.media_type == "video")
