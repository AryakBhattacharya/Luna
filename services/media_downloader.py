from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Callable, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

import httpx


from services.media_auth import (
    BROWSER_PROFILE_DIR,
    auto_login_with_credentials,
    find_chromium_browser,
    get_cookies_file,
)
from services.media_detectors import (
    classify_threads_page_error,
    deduplicate_candidates,
    detect_html_media_candidates,
    extension_from_mime,
    extract_threads_post_id,
    infer_extension_from_url,
    infer_mime_from_extension,
    is_avatar_or_ui_asset,
    parse_threads_embedded_json,
)
from services.media_models import (
    IMAGE_EXTENSIONS,
    STREAMING_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ExtractionDiagnostics,
    MediaCandidate,
    make_media_id,
)


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

BOT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

FB_CRAWLER_HEADERS = {
    "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

SHORTENER_HOSTS = {
    "fb.watch",
    "t.co",
    "bit.ly",
    "tinyurl.com",
    "ow.ly",
    "buff.ly",
    "redd.it",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "pin.it",
    "instagr.am",
    "youtu.be",
}

TRACKING_QUERY_PARAMS = {
    "igsh",
    "igshid",
    "si",
    "fbclid",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_name",
    "rdt",
    "share_id",
    "ref",
    "ref_src",
    "s",
    "t",
    "fqnt",
    "xmt",
}

FORMAT_PRESETS = {
    "best_mp4": {
        "label": "Best Video (MP4)",
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "1080p": {
        "label": "1080p (MP4)",
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "720p": {
        "label": "720p (MP4)",
        "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "merge_output_format": "mp4",
        "audio_only": False,
    },
    "mp3": {
        "label": "Audio Only (MP3)",
        "format": "bestaudio/best",
        "merge_output_format": None,
        "audio_only": True,
        "audio_codec": "mp3",
    },
    "m4a": {
        "label": "Audio Only (M4A)",
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "merge_output_format": None,
        "audio_only": True,
        "audio_codec": "m4a",
    },
}


class DownloadCancelledError(Exception):
    """Raised when the user cancels an active media download."""


@dataclass
class DownloadResult:
    success: bool
    platform: str
    original_url: str
    resolved_url: str
    title: str = ""
    file_path: str = ""
    file_paths: list[str] = field(default_factory=list)
    error: str = ""
    diagnostics: Optional[ExtractionDiagnostics] = None

    def __post_init__(self):
        if self.file_path and not self.file_paths:
            self.file_paths = [self.file_path]
        elif self.file_paths and not self.file_path:
            self.file_path = self.file_paths[0]


@dataclass
class ExtractedMediaItem:
    url: str
    is_video: bool = False
    thumb_url: str = ""
    index: int = 1
    media_id: str = ""
    media_type: str = ""
    mime_type: Optional[str] = None
    extension: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    file_size: Optional[int] = None
    duration: Optional[float] = None
    resolution: Optional[str] = None
    source_platform: str = "Web"
    post_id: Optional[str] = None
    authentication_required: bool = False
    download_supported: bool = True

    def __post_init__(self):
        if not self.media_type:
            self.media_type = "video" if self.is_video else "image"
        else:
            self.is_video = self.media_type == "video"
        if not self.media_id and self.url:
            self.media_id = make_media_id(self.url, self.media_type, self.index)
        if not self.resolution and self.width and self.height:
            self.resolution = f"{self.width}x{self.height}"

    @classmethod
    def from_candidate(cls, c: MediaCandidate) -> "ExtractedMediaItem":
        return cls(
            url=c.url,
            is_video=c.is_video,
            thumb_url=c.thumb_url,
            index=c.index,
            media_id=c.media_id,
            media_type=c.media_type,
            mime_type=c.mime_type,
            extension=c.extension,
            width=c.width,
            height=c.height,
            file_size=c.file_size,
            duration=c.duration,
            resolution=c.resolution,
            source_platform=c.source_platform,
            post_id=c.post_id,
            authentication_required=c.authentication_required,
            download_supported=c.download_supported,
        )


@dataclass
class ExtractionResult:
    success: bool
    platform: str
    original_url: str
    resolved_url: str
    title: str = ""
    items: list[ExtractedMediaItem] = field(default_factory=list)
    error: str = ""
    diagnostics: Optional[ExtractionDiagnostics] = None


def default_download_dir() -> str:
    downloads = Path.home() / "Downloads" / "Luna"
    return str(downloads)


def clean_input_url(raw_url: str) -> str:
    url = (raw_url or "").strip().strip("<>\"'")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    return url


def _host_matches(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if _host_matches(host, ("youtube.com", "youtu.be", "youtube-nocookie.com")):
        return "YouTube"
    if _host_matches(host, ("facebook.com", "fb.watch", "fb.com")):
        return "Facebook"
    if _host_matches(host, ("instagram.com", "instagr.am")):
        return "Instagram"
    if _host_matches(host, ("threads.net", "threads.com")):
        return "Threads"
    if _host_matches(host, ("x.com", "twitter.com", "fxtwitter.com", "vxtwitter.com", "fixupx.com", "t.co")):
        return "X (Twitter)"
    if _host_matches(host, ("reddit.com", "redd.it", "rxddit.com", "vxreddit.com", "v.redd.it")):
        return "Reddit"
    if _host_matches(host, ("tiktok.com",)):
        return "TikTok"
    return host.removeprefix("www.") or "Web"


def is_share_or_short_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path or ""
    if host in SHORTENER_HOSTS:
        return True
    if "/share/" in path or path.endswith("/share"):
        return True
    if "reddit.com" in host and re.search(r"/s/[A-Za-z0-9]+", path):
        return True
    return False


def strip_tracking_params(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return url
    qs = parse_qs(parsed.query, keep_blank_values=False)
    filtered = {k: v for k, v in qs.items() if k.lower() not in TRACKING_QUERY_PARAMS}
    new_query = urlencode(filtered, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def _is_generic_login_or_home(candidate: str) -> bool:
    parsed = urlparse(candidate)
    path = (parsed.path or "/").rstrip("/")
    if not path:
        return True
    lowered = path.lower()
    if lowered in ("/login", "/accounts/login", "/share"):
        return True
    if "/login/" in lowered or "checkpoint" in lowered:
        return True
    return False


def _extract_canonical_from_html(html_text: str, base_url: str) -> Optional[str]:
    if not html_text:
        return None

    patterns = [
        r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:url["\']',
        r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
        r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']canonical["\']',
        r'<meta[^>]+http-equiv=["\']refresh["\'][^>]+content=["\'][^"\']*url=([^"\'>\s]+)["\']',
        r'"canonical_url"\s*:\s*"([^"]+)"',
        r'window\.location(?:\.href)?\s*=\s*["\']([^"\']+)["\']',
        r'location\.replace\(\s*["\']([^"\']+)["\']\s*\)',
    ]

    for pat in patterns:
        match = re.search(pat, html_text, re.IGNORECASE)
        if not match:
            continue
        raw = html.unescape(match.group(1)).replace("\\/", "/").strip()
        if raw.startswith("//"):
            raw = "https:" + raw
        elif raw.startswith("/"):
            parsed_base = urlparse(base_url)
            raw = f"{parsed_base.scheme}://{parsed_base.netloc}{raw}"
        if raw.startswith("http") and not _is_generic_login_or_home(raw):
            return raw

    fb_match = re.search(
        r'https?:\\/\\/(?:www\.|m\.)?facebook\.com\\/(?:reel|watch|[^"\\]+\\/videos|[^"\\]+\\/posts)\\/[^"\\\s<>]+',
        html_text,
    )
    if fb_match:
        return fb_match.group(0).replace("\\/", "/")

    return None


def resolve_media_url(url: str, timeout: float = 15.0) -> str:
    """
    Resolve /share/, /s/, and shortener links to their canonical post/media URLs
    so yt-dlp and fallback extractors can handle them reliably.
    """
    cleaned = clean_input_url(url)
    if not cleaned:
        return ""

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host in ("fxtwitter.com", "vxtwitter.com", "fixupx.com", "www.fxtwitter.com", "www.vxtwitter.com"):
        cleaned = urlunparse(parsed._replace(netloc="x.com"))
    elif host in ("ddinstagram.com", "www.ddinstagram.com"):
        cleaned = urlunparse(parsed._replace(netloc="www.instagram.com"))
    elif host in ("rxddit.com", "vxreddit.com", "www.rxddit.com", "www.vxreddit.com"):
        cleaned = urlunparse(parsed._replace(netloc="www.reddit.com"))

    if not is_share_or_short_url(cleaned):
        return strip_tracking_params(cleaned)

    try:
        cookies = _load_httpx_cookies_for_domain(cleaned)
        with httpx.Client(follow_redirects=True, timeout=timeout, headers=DEFAULT_HEADERS, cookies=cookies or None) as client:
            resp = client.get(cleaned)
            final_url = str(resp.url)
            if is_share_or_short_url(final_url) or _is_generic_login_or_home(final_url):
                extracted = _extract_canonical_from_html(resp.text, final_url)
                if extracted:
                    final_url = extracted
            return strip_tracking_params(final_url)
    except Exception:
        return strip_tracking_params(cleaned)


def _find_ffmpeg() -> Optional[str]:
    found = shutil.which("ffmpeg")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        winget_root = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_root.is_dir():
            for exe in winget_root.rglob("ffmpeg.exe"):
                return str(exe)
    return None


def _find_chromium_browser() -> Optional[str]:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("msedge") or shutil.which("chrome")


def _sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    if not cleaned:
        cleaned = "luna_media"
    return cleaned[:max_len]


def _extract_media_from_html(html_text: str) -> tuple[Optional[str], str, bool]:
    """
    Extract (media_url, title, is_video) from HTML meta tags or embedded JSON.
    """
    title_match = re.search(
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        html_text,
        re.IGNORECASE,
    )
    title = html.unescape(title_match.group(1)).strip() if title_match else ""

    video_patterns = [
        r'<meta[^>]+property=["\']og:video:secure_url["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+property=["\']og:video["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+name=["\']twitter:player:stream["\'][^>]+content=["\']([^"\']+)["\']',
        r'"video_versions"\s*:\s*\[\s*\{[^}]*"url"\s*:\s*"([^"]+)"',
        r'"playback_url"\s*:\s*"([^"]+)"',
    ]
    for pat in video_patterns:
        m = re.search(pat, html_text, re.IGNORECASE)
        if m:
            media_url = html.unescape(m.group(1)).replace("\\/", "/").replace("\\u0026", "&")
            if media_url.startswith("http"):
                return media_url, title, True

    image_patterns = [
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'"image_versions2"\s*:\s*\{\s*"candidates"\s*:\s*\[\s*\{[^}]*"url"\s*:\s*"([^"]+)"',
    ]
    for pat in image_patterns:
        m = re.search(pat, html_text, re.IGNORECASE)
        if m:
            media_url = html.unescape(m.group(1)).replace("\\/", "/").replace("\\u0026", "&")
            if media_url.startswith("http"):
                return media_url, title, False

    return None, title, False


def _extract_all_og_media(html_text: str) -> tuple[list[tuple[str, bool]], str]:
    """Extract all (media_url, is_video) items from OG/Twitter meta tags."""
    title_match = re.search(
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        html_text,
        re.IGNORECASE,
    )
    title = html.unescape(title_match.group(1)).strip() if title_match else ""
    items: list[tuple[str, bool]] = []
    seen: set[str] = set()

    for pat in (
        r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+name=["\']twitter:player:stream["\'][^>]+content=["\']([^"\']+)["\']',
    ):
        for m in re.finditer(pat, html_text, re.IGNORECASE):
            u = html.unescape(m.group(1)).replace("\\/", "/").replace("\\u0026", "&")
            if u.startswith("http") and u not in seen:
                seen.add(u)
                items.append((u, True))

    for pat in (
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
    ):
        for m in re.finditer(pat, html_text, re.IGNORECASE):
            u = html.unescape(m.group(1)).replace("\\/", "/").replace("\\u0026", "&")
            if u.startswith("http") and u not in seen:
                seen.add(u)
                items.append((u, False))

    return items, title


def _detect_magic_extension(header_bytes: bytes) -> Optional[str]:
    """Detect true image/video file extension from magic bytes."""
    if not header_bytes:
        return None
    if header_bytes.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header_bytes.startswith(b"GIF87a") or header_bytes.startswith(b"GIF89a"):
        return ".gif"
    if header_bytes.startswith(b"BM"):
        return ".bmp"
    if len(header_bytes) >= 12 and header_bytes[:4] == b"RIFF" and header_bytes[8:12] == b"WEBP":
        return ".webp"
    if len(header_bytes) >= 12 and header_bytes[4:8] == b"ftyp":
        brand = header_bytes[8:12].lower()
        if brand in (b"avif", b"avis"):
            return ".avif"
        if brand in (b"heic", b"heix", b"mif1"):
            return ".heic"
        if brand == b"qt  ":
            return ".mov"
        return ".mp4"
    if header_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        return ".webm"
    head_txt = header_bytes[:256].lstrip().lower()
    if head_txt.startswith(b"<svg") or (head_txt.startswith(b"<?xml") and b"<svg" in head_txt):
        return ".svg"
    return None


def _verify_downloaded_media(file_path: str, ext: str) -> None:
    """Verify non-empty file and validate raster image integrity when Pillow is available."""
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        raise ValueError("Downloaded file is empty.")
    if ext.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"):
        try:
            from PIL import Image
            with Image.open(file_path) as img:
                img.verify()
        except ImportError:
            pass
        except Exception as exc:
            try:
                os.remove(file_path)
            except OSError:
                pass
            raise ValueError(f"Downloaded image failed integrity check: {exc}") from exc


def _download_streaming_manifest(
    manifest_url: str,
    output_dir: str,
    title: str,
    headers: Optional[dict[str, str]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> str:
    """Download an HLS (.m3u8) or DASH (.mpd) stream to MP4 using ffmpeg or yt-dlp."""
    os.makedirs(output_dir, exist_ok=True)
    base_name = _sanitize_filename(title or "video")
    target = os.path.join(output_dir, f"{base_name}.mp4")
    counter = 1
    while os.path.exists(target):
        target = os.path.join(output_dir, f"{base_name} ({counter}).mp4")
        counter += 1

    ffmpeg_path = _find_ffmpeg()
    if ffmpeg_path:
        if on_progress:
            on_progress(10.0, "Downloading stream segments...")
        hdrs = headers or DEFAULT_HEADERS
        ua = hdrs.get("User-Agent", DEFAULT_HEADERS["User-Agent"])
        cmd = [
            ffmpeg_path,
            "-y",
            "-user_agent", ua,
            "-i", manifest_url,
            "-c", "copy",
            "-bsf:a", "aac_adtstoasc",
            target,
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        while proc.poll() is None:
            if cancel_check and cancel_check():
                proc.terminate()
                raise DownloadCancelledError("Download cancelled by user.")
            time.sleep(0.25)
        if proc.returncode == 0 and os.path.exists(target) and os.path.getsize(target) > 0:
            if on_progress:
                on_progress(100.0, "Stream assembled.")
            return target
        if os.path.exists(target):
            try:
                os.remove(target)
            except OSError:
                pass

    # Fallback to yt-dlp for manifest download
    import yt_dlp
    ydl_opts: dict = {
        "outtmpl": target,
        "quiet": True,
        "no_warnings": True,
        "http_headers": headers or DEFAULT_HEADERS,
        "retries": 3,
        "fragment_retries": 3,
    }
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = ffmpeg_path
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([manifest_url])
    if os.path.exists(target) and os.path.getsize(target) > 0:
        return target
    raise ValueError(f"Failed to download streaming manifest: {manifest_url}")


def _download_direct_file(
    media_url: str,
    output_dir: str,
    title: str,
    default_ext: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    headers: Optional[dict[str, str]] = None,
) -> str:
    os.makedirs(output_dir, exist_ok=True)
    url_ext = infer_extension_from_url(media_url)
    if url_ext in STREAMING_EXTENSIONS:
        return _download_streaming_manifest(
            media_url, output_dir, title, headers=headers, on_progress=on_progress, cancel_check=cancel_check
        )

    ext = url_ext or default_ext
    if ext not in (IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | {".mp3", ".m4a"}):
        ext = default_ext

    base_name = _sanitize_filename(title or "media")
    target = os.path.join(output_dir, f"{base_name}{ext}")
    counter = 1
    while os.path.exists(target):
        target = os.path.join(output_dir, f"{base_name} ({counter}){ext}")
        counter += 1

    req_headers = dict(headers or DEFAULT_HEADERS)
    last_exc: Optional[Exception] = None
    for attempt in range(3):
        try:
            with httpx.Client(follow_redirects=True, timeout=60.0, headers=req_headers) as client:
                with client.stream("GET", media_url) as resp:
                    resp.raise_for_status()
                    ctype = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                    mime_ext = extension_from_mime(ctype)
                    if mime_ext in STREAMING_EXTENSIONS:
                        return _download_streaming_manifest(
                            media_url, output_dir, title, headers=req_headers, on_progress=on_progress, cancel_check=cancel_check
                        )

                    total = int(resp.headers.get("content-length") or 0)
                    downloaded = 0
                    first_chunk_checked = False
                    detected_ext = mime_ext or ext

                    with open(target, "wb") as f:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            if cancel_check and cancel_check():
                                raise DownloadCancelledError("Download cancelled by user.")
                            if not chunk:
                                continue
                            if not first_chunk_checked:
                                first_chunk_checked = True
                                magic_ext = _detect_magic_extension(chunk[:512])
                                if magic_ext:
                                    detected_ext = magic_ext
                            f.write(chunk)
                            downloaded += len(chunk)
                            if on_progress and total > 0:
                                pct = min(100.0, (downloaded / total) * 100.0)
                                on_progress(pct, f"Downloading: {pct:.1f}%")

                    if detected_ext and detected_ext != ext:
                        new_target = os.path.join(output_dir, f"{base_name}{detected_ext}")
                        c_idx = 1
                        while os.path.exists(new_target):
                            new_target = os.path.join(output_dir, f"{base_name} ({c_idx}){detected_ext}")
                            c_idx += 1
                        os.replace(target, new_target)
                        target = new_target
                        ext = detected_ext

                    _verify_downloaded_media(target, ext)
                    return target
        except DownloadCancelledError:
            if os.path.exists(target):
                try:
                    os.remove(target)
                except OSError:
                    pass
            raise
        except Exception as exc:
            last_exc = exc
            if os.path.exists(target):
                try:
                    os.remove(target)
                except OSError:
                    pass
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))

    raise last_exc or RuntimeError(f"Failed to download {media_url}")


def _download_candidates(
    candidates: list[MediaCandidate],
    output_dir: str,
    title: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[str]:
    paths: list[str] = []
    total_items = len(candidates)
    for idx, cand in enumerate(candidates, start=1):
        if cancel_check and cancel_check():
            raise DownloadCancelledError("Download cancelled by user.")
        item_title = f"{title} ({idx})" if total_items > 1 else title
        default_ext = cand.extension or (".mp4" if cand.is_video else ".jpg")
        if on_progress:
            on_progress(((idx - 1) / max(1, total_items)) * 100.0, f"Downloading item {idx}/{total_items}...")
        path = _download_direct_file(
            cand.url,
            output_dir,
            item_title,
            default_ext,
            on_progress=on_progress if total_items == 1 else None,
            cancel_check=cancel_check,
            headers=cand.http_headers or None,
        )
        paths.append(path)
    if on_progress and paths:
        on_progress(100.0, f"Saved {len(paths)} file(s)")
    return paths


def _download_media_list(
    items: list[tuple[str, bool]],
    output_dir: str,
    title: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[str]:
    paths: list[str] = []
    total_items = len(items)
    for idx, (media_url, is_video) in enumerate(items, start=1):
        if cancel_check and cancel_check():
            raise DownloadCancelledError("Download cancelled by user.")
        item_title = f"{title} ({idx})" if total_items > 1 else title
        default_ext = ".mp4" if is_video else ".jpg"
        if on_progress:
            on_progress(((idx - 1) / max(1, total_items)) * 100.0, f"Downloading item {idx}/{total_items}...")
        path = _download_direct_file(
            media_url,
            output_dir,
            item_title,
            default_ext,
            on_progress=on_progress if total_items == 1 else None,
            cancel_check=cancel_check,
        )
        paths.append(path)
    if on_progress and paths:
        on_progress(100.0, f"Saved {len(paths)} file(s)")
    return paths


def _extract_ig_graphql_carousel(body_text: str, shortcode: str = "") -> tuple[list[tuple[str, bool]], str]:
    """
    Extract ordered (url, is_video) items and '<username> - <caption>' title from
    Instagram's embedded/GraphQL JSON (`carousel_media`, `video_versions`, `image_versions2`).
    """
    if not body_text:
        return [], ""

    # Locate the JSON chunk matching shortcode if possible, else first carousel_media
    search_start = 0
    if shortcode:
        sc_pos = body_text.find(f'"{shortcode}"')
        if sc_pos >= 0:
            search_start = max(0, sc_pos - 4000)

    k = '"carousel_media":['
    idx = body_text.find(k, search_start)
    if idx < 0:
        idx = body_text.find(k)
    if idx < 0:
        return [], ""

    try:
        arr, _ = json.JSONDecoder().raw_decode(body_text[idx + len(k) - 1:])
    except Exception:
        return [], ""
    if not isinstance(arr, list) or not arr:
        return [], ""

    items: list[tuple[str, bool]] = []
    thumbs: dict[str, str] = {}
    seen: set[str] = set()
    for node in arr:
        if not isinstance(node, dict):
            continue
        cands = (node.get("image_versions2") or {}).get("candidates") or []
        best_thumb = ""
        if isinstance(cands, list) and cands:
            best_i = max(
                (c for c in cands if isinstance(c, dict) and c.get("url")),
                key=lambda c: int(c.get("width") or 0) * int(c.get("height") or 0),
                default=None,
            )
            if best_i:
                best_thumb = str(best_i["url"]).strip()
        vids = node.get("video_versions") or []
        if isinstance(vids, list) and vids:
            best_v = max(
                (v for v in vids if isinstance(v, dict) and v.get("url")),
                key=lambda v: int(v.get("width") or 0) * int(v.get("height") or 0),
                default=None,
            )
            if best_v:
                u = str(best_v["url"]).strip()
                if u.startswith("http") and u not in seen:
                    seen.add(u)
                    items.append((u, True))
                    if best_thumb.startswith("http"):
                        thumbs[u] = best_thumb
                    continue
        if best_thumb.startswith("http") and best_thumb not in seen:
            seen.add(best_thumb)
            items.append((best_thumb, False))

    # Extract username + caption from surrounding context
    ctx = body_text[max(0, idx - 6000):min(len(body_text), idx + 60000)]
    username = ""
    m_user = re.search(r'"user"\s*:\s*\{[^{}]*"username"\s*:\s*"([^"]+)"', ctx)
    if not m_user:
        m_user = re.search(r'"username"\s*:\s*"([^"]+)"', ctx)
    if m_user:
        username = m_user.group(1).strip()

    caption = ""
    m_cap = re.search(r'"caption"\s*:\s*\{[^{}]*"text"\s*:\s*"((?:[^"\\]|\\.)*)"', ctx)
    if m_cap:
        try:
            caption = json.loads(f'"{m_cap.group(1)}"')
        except Exception:
            caption = m_cap.group(1)
        caption = " ".join(caption.split()).strip()[:80].strip()

    if username and caption:
        title = f"{username} - {caption}"
    elif username:
        title = username
    elif caption:
        title = caption
    else:
        title = ""

    return items, title


def _extract_ig_story_media(body_text: str, story_user: str = "") -> tuple[list[ExtractedMediaItem], str]:
    """Extract story slides (videos & images) from Instagram reels_media JSON."""
    if not body_text:
        return [], ""
    for key in ('"reels_media":[', '"reels":{'):
        idx = body_text.find(key)
        if idx < 0:
            continue
        brace_or_arr = body_text.find("[" if key.endswith("[") else "{", idx)
        if brace_or_arr < 0:
            continue
        try:
            parsed, _ = json.JSONDecoder().raw_decode(body_text[brace_or_arr:])
        except Exception:
            continue
        reels = parsed if isinstance(parsed, list) else list(parsed.values()) if isinstance(parsed, dict) else []
        for reel in reels:
            if not isinstance(reel, dict):
                continue
            uname = str((reel.get("user") or {}).get("username") or "").strip()
            if story_user and uname and uname.lower() != story_user.lower():
                continue
            raw_items = reel.get("items") or []
            out: list[ExtractedMediaItem] = []
            for i, node in enumerate(raw_items, start=1):
                if not isinstance(node, dict):
                    continue
                cands = (node.get("image_versions2") or {}).get("candidates") or []
                thumb = ""
                if cands:
                    bi = max((c for c in cands if isinstance(c, dict) and c.get("url")), key=lambda c: int(c.get("width") or 0) * int(c.get("height") or 0), default=None)
                    if bi:
                        thumb = str(bi["url"]).strip()
                vids = node.get("video_versions") or []
                if vids:
                    bv = max((v for v in vids if isinstance(v, dict) and v.get("url")), key=lambda v: int(v.get("width") or 0) * int(v.get("height") or 0), default=None)
                    if bv:
                        out.append(ExtractedMediaItem(url=str(bv["url"]).strip(), is_video=True, thumb_url=thumb, index=i))
                        continue
                if thumb:
                    out.append(ExtractedMediaItem(url=thumb, is_video=False, thumb_url=thumb, index=i))
            if out:
                return out, f"{uname or story_user} - Story"
    return [], ""


def _extract_ig_graphql_carousel_with_thumbs(body_text: str, shortcode: str = "") -> tuple[list[ExtractedMediaItem], str]:
    """Same as _extract_ig_graphql_carousel but returns ExtractedMediaItem with video thumb_url."""
    items, title = _extract_ig_graphql_carousel(body_text, shortcode=shortcode)
    if not items:
        return [], title
    # Re-read thumbs from carousel_media if present
    thumbs_map: dict[str, str] = {}
    k = '"carousel_media":['
    idx = body_text.find(k)
    if idx >= 0:
        try:
            arr, _ = json.JSONDecoder().raw_decode(body_text[idx + len(k) - 1:])
            if isinstance(arr, list):
                for node in arr:
                    if not isinstance(node, dict):
                        continue
                    vids = node.get("video_versions") or []
                    cands = (node.get("image_versions2") or {}).get("candidates") or []
                    if vids and cands:
                        bv = max((v for v in vids if isinstance(v, dict) and v.get("url")), key=lambda v: int(v.get("width") or 0) * int(v.get("height") or 0), default=None)
                        bi = max((c for c in cands if isinstance(c, dict) and c.get("url")), key=lambda c: int(c.get("width") or 0) * int(c.get("height") or 0), default=None)
                        if bv and bi:
                            thumbs_map[str(bv["url"]).strip()] = str(bi["url"]).strip()
        except Exception:
            pass
    out = [
        ExtractedMediaItem(
            url=u,
            is_video=is_v,
            thumb_url=thumbs_map.get(u, "" if is_v else u),
            index=i,
        )
        for i, (u, is_v) in enumerate(items, start=1)
    ]
    return out, title


async def _cdp_extract_dom_media(
    url: str,
    wait_seconds: float = 4.5,
    cookies_browser: str = "",
) -> dict:
    """
    Use headless Edge/Chrome/Brave via CDP with Luna's persistent media profile
    to render JS-heavy pages (Instagram carousels, Threads posts) and collect all
    post images/videos via Network JSON interception + DOM fallback.
    """
    import websockets

    browser = find_chromium_browser(cookies_browser)
    if not browser:
        return {"error": "No Edge/Chrome/Brave browser found"}

    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    port = 19220 + (os.getpid() % 500)
    proc = subprocess.Popen(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={BROWSER_PROFILE_DIR}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ws_url = None
        for _ in range(30):
            try:
                tabs = httpx.get(f"http://127.0.0.1:{port}/json", timeout=1.0).json()
                for t in tabs:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
                if ws_url:
                    break
            except Exception:
                await asyncio.sleep(0.2)

        if not ws_url:
            return {"error": "Browser CDP failed to start"}

        async with websockets.connect(ws_url, max_size=20_000_000) as ws:
            await ws.send(json.dumps({"id": 100, "method": "Network.enable"}))
            await ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))

            m_sc = re.search(r"/(?:p|reel|reels|tv|post)/([A-Za-z0-9_-]+)", url)
            shortcode = m_sc.group(1) if m_sc else ""
            is_threads = "threads.net" in url.lower() or "threads.com" in url.lower()
            m_story = re.search(r"/stories/([^/?#]+)", url)
            story_user = m_story.group(1) if m_story else ""
            is_story_url = bool(story_user)
            captured_req_ids: list[str] = []
            net_videos: list[dict] = []
            net_images: list[dict] = []
            deadline = asyncio.get_event_loop().time() + wait_seconds
            while asyncio.get_event_loop().time() < deadline:
                try:
                    ev = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.35))
                    if ev.get("method") == "Network.responseReceived":
                        resp_obj = (ev.get("params") or {}).get("response", {})
                        resp_u = resp_obj.get("url", "")
                        resp_mime = (resp_obj.get("mimeType") or "").split(";", 1)[0].strip().lower()
                        if is_story_url:
                            if "reels_media" in resp_u or (story_user and story_user in resp_u):
                                rid = (ev.get("params") or {}).get("requestId")
                                if rid and rid not in captured_req_ids:
                                    captured_req_ids.append(rid)
                        elif (shortcode and shortcode in resp_u) or "graphql/query" in resp_u or "api/graphql" in resp_u:
                            rid = (ev.get("params") or {}).get("requestId")
                            if rid and rid not in captured_req_ids:
                                captured_req_ids.append(rid)
                        if resp_u.startswith(("http://", "https://")):
                            if (
                                resp_mime.startswith("video/")
                                or resp_mime in ("application/vnd.apple.mpegurl", "application/x-mpegurl", "application/dash+xml")
                                or re.search(r"\.(mp4|webm|mov|m4v|m3u8|mpd)(\?|$)", resp_u, re.IGNORECASE)
                            ):
                                if not any(v["url"] == resp_u for v in net_videos):
                                    net_videos.append({"url": resp_u, "mime_type": resp_mime})
                            elif resp_mime.startswith("image/") and not is_avatar_or_ui_asset(resp_u):
                                if not any(im["url"] == resp_u for im in net_images):
                                    net_images.append({"url": resp_u, "mime_type": resp_mime})
                except asyncio.TimeoutError:
                    pass

            # First try extracting full story, Threads JSON, or Instagram carousel_media JSON
            best_items: list[tuple[str, bool]] = []
            best_title = ""
            best_body_str = ""
            for req_idx, rid in enumerate(captured_req_ids[:12]):
                msg_id = 200 + req_idx
                await ws.send(json.dumps({"id": msg_id, "method": "Network.getResponseBody", "params": {"requestId": rid}}))
                while True:
                    resp_msg = json.loads(await ws.recv())
                    if resp_msg.get("id") == msg_id:
                        body_str = (resp_msg.get("result") or {}).get("body", "")
                        if is_story_url and body_str:
                            st_items, st_title = _extract_ig_story_media(body_str, story_user=story_user)
                            if st_items:
                                return {
                                    "title": st_title,
                                    "ordered_items": [(it.url, it.is_video) for it in st_items],
                                    "rich_items": [
                                        {"url": it.url, "is_video": it.is_video, "thumb_url": it.thumb_url, "index": it.index}
                                        for it in st_items
                                    ],
                                    "videos": [it.url for it in st_items if it.is_video],
                                    "imgs": [it.url for it in st_items if not it.is_video],
                                    "text": "",
                                }
                        elif is_threads and body_str:
                            th_cands, th_title = parse_threads_embedded_json(
                                body_str, post_id=shortcode or None, method="cdp_threads_graphql"
                            )
                            if th_cands:
                                return {
                                    "title": th_title,
                                    "ordered_items": [(c.url, c.is_video) for c in th_cands],
                                    "rich_items": [c.to_dict() for c in th_cands],
                                    "videos": [c.url for c in th_cands if c.is_video],
                                    "imgs": [c.url for c in th_cands if not c.is_video],
                                    "text": "",
                                }
                        elif body_str and "carousel_media" in body_str:
                            items_found, title_found = _extract_ig_graphql_carousel(body_str, shortcode=shortcode)
                            if len(items_found) > len(best_items):
                                best_items = items_found
                                best_title = title_found or best_title
                                best_body_str = body_str
                        break
            if best_items:
                rich_items, _ = _extract_ig_graphql_carousel_with_thumbs(best_body_str, shortcode=shortcode)
                return {
                    "title": best_title,
                    "ordered_items": best_items,
                    "rich_items": [
                        {"url": it.url, "is_video": it.is_video, "thumb_url": it.thumb_url, "index": it.index}
                        for it in rich_items
                    ] if rich_items else [],
                    "videos": [u for u, is_v in best_items if is_v],
                    "imgs": [u for u, is_v in best_items if not is_v],
                    "text": "",
                }

            if is_story_url:
                return {
                    "title": f"{story_user} - Story",
                    "text": "",
                    "videos": [],
                    "imgs": [],
                    "error": f"Could not extract active stories for @{story_user}. Stories require an active Instagram login in Settings → Integrations & Accounts, or @{story_user} has no active story.",
                }

            js_collect = """
            (async () => {
                const seenVids = new Set();
                const seenImgs = new Set();
                const posters = [];
                const pickSrcset = (el) => {
                    const ss = el.getAttribute('srcset') || '';
                    if (!ss) return '';
                    let best = '', bestW = -1;
                    for (const part of ss.split(',')) {
                        const tok = part.trim().split(/\\s+/);
                        if (!tok[0]) continue;
                        const w = tok[1] && tok[1].endsWith('w') ? parseInt(tok[1], 10) : 1;
                        if (w > bestW) { bestW = w; best = tok[0]; }
                    }
                    return best;
                };
                const collect = () => {
                    const root = document.querySelector('article') || document.querySelector('main') || document.querySelector('[role="main"]') || document;
                    for (const v of root.querySelectorAll('video')) {
                        const s = v.currentSrc || v.src || (v.querySelector('source') || {}).src || '';
                        if (s && s.startsWith('http')) seenVids.add(s);
                        if (v.poster && v.poster.startsWith('http')) posters.push(v.poster);
                    }
                    const mediaScope = root.querySelector('ul') || root;
                    for (const i of mediaScope.querySelectorAll('img')) {
                        const s = pickSrcset(i) || i.currentSrc || i.src || '';
                        if (!s.startsWith('http')) continue;
                        if (s.includes('rsrc.php') || s.includes('t51.82787-19') || s.includes('s150x150')) continue;
                        if ((i.naturalWidth || 0) >= 200 || s.includes('t51.')) {
                            seenImgs.add(s);
                        }
                    }
                };
                collect();
                // Advance Instagram/Threads carousels up to 25 slides
                for (let step = 0; step < 25; step++) {
                    const nextBtn = document.querySelector(
                        'button[aria-label="Next"], button[aria-label*="Next"], div[role="button"][aria-label="Next"], div[role="button"][aria-label*="Next"]'
                    );
                    if (!nextBtn) break;
                    nextBtn.click();
                    await new Promise(r => setTimeout(r, 450));
                    collect();
                }
                const userEl = document.querySelector('article header a, main header a, [role="main"] a[href^="/@"]');
                const capEl = document.querySelector('article h1, main h1');
                const uname = userEl ? (userEl.innerText || '').trim().replace(/^@/, '') : '';
                const cap = capEl ? (capEl.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80) : '';
                const builtTitle = (uname && cap) ? (uname + ' - ' + cap) : (uname || document.title || '');
                return JSON.stringify({
                    title: builtTitle,
                    text: (document.body ? document.body.innerText : '').slice(0, 800),
                    html: document.documentElement ? document.documentElement.outerHTML : '',
                    videos: [...seenVids],
                    imgs: [...seenImgs],
                    posters: posters
                });
            })()
            """
            await ws.send(
                json.dumps(
                    {
                        "id": 2,
                        "method": "Runtime.evaluate",
                        "params": {
                            "expression": js_collect,
                            "awaitPromise": True,
                            "returnByValue": True,
                        },
                    }
                )
            )
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == 2:
                    val = msg.get("result", {}).get("result", {}).get("value", "{}")
                    dom_data = json.loads(val)
                    dom_html = dom_data.pop("html", "")
                    if is_threads and dom_html:
                        th_cands, th_title = parse_threads_embedded_json(
                            dom_html, post_id=shortcode or None, method="cdp_threads_dom_json"
                        )
                        if th_cands:
                            return {
                                "title": th_title or dom_data.get("title", ""),
                                "ordered_items": [(c.url, c.is_video) for c in th_cands],
                                "rich_items": [c.to_dict() for c in th_cands],
                                "videos": [c.url for c in th_cands if c.is_video],
                                "imgs": [c.url for c in th_cands if not c.is_video],
                                "text": dom_data.get("text", ""),
                            }
                    # Merge network-captured videos when MSE/blob: hid the direct URL from DOM
                    if not dom_data.get("videos") and net_videos:
                        dom_data["videos"] = [v["url"] for v in net_videos]
                        posters = dom_data.get("posters") or []
                        if posters:
                            dom_data["imgs"] = [im for im in (dom_data.get("imgs") or []) if im not in posters]
                    return dom_data
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def _try_browser_dom_fallback(
    resolved_url: str,
    output_dir: str,
    platform: str,
    cookies_browser: str = "",
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> tuple[list[str], str, str]:
    """
    Returns (file_paths, title, error_message).
    """
    try:
        data = asyncio.run(_cdp_extract_dom_media(resolved_url, cookies_browser=cookies_browser))
    except Exception as exc:
        return [], "", str(exc)

    if data.get("error"):
        return [], "", data["error"]

    title = data.get("title") or platform
    body_text = (data.get("text") or "").lower()
    ordered = data.get("ordered_items")
    if isinstance(ordered, list) and ordered:
        items = [(str(u), bool(is_v)) for u, is_v in ordered if str(u).startswith("http")]
    else:
        videos = [u for u in (data.get("videos") or []) if u.startswith("http")]
        imgs = [u for u in (data.get("imgs") or []) if u.startswith("http")]
        items = [(v, True) for v in videos] + [(i, False) for i in imgs]
    if not items and any(p in body_text for p in ("isn't available to everyone", "log in", "sign in")):
        # Try automatic backend login if the user saved credentials in Settings
        if auto_login_with_credentials(platform, preferred_browser=cookies_browser):
            try:
                data = asyncio.run(_cdp_extract_dom_media(resolved_url, cookies_browser=cookies_browser))
                videos = [u for u in (data.get("videos") or []) if u.startswith("http")]
                imgs = [u for u in (data.get("imgs") or []) if u.startswith("http")]
                items = [(v, True) for v in videos] + [(i, False) for i in imgs]
            except Exception:
                pass

    if not items:
        if any(p in body_text for p in ("isn't available to everyone", "log in", "sign in")):
            return (
                [],
                title,
                f"This {platform} post requires login or is age-restricted. Open Settings → Media Accounts to sign in once or save your credentials.",
            )
        return [], title, ""

    paths = _download_media_list(items, output_dir, title, on_progress=on_progress, cancel_check=cancel_check)
    return paths, title, ""


def _try_reddit_vx_fallback(
    resolved_url: str,
    output_dir: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[tuple[list[str], str]]:
    """
    Use vxreddit.com with Discordbot UA to bypass Reddit's unauthenticated block,
    extracting direct MP4 video or i.redd.it image/gallery items.
    """
    parsed = urlparse(resolved_url)
    if not _host_matches((parsed.hostname or "").lower(), ("reddit.com", "redd.it")):
        return None

    vx_url = urlunparse(parsed._replace(netloc="vxreddit.com"))
    with httpx.Client(follow_redirects=True, timeout=15.0, headers=BOT_HEADERS) as client:
        resp = client.get(vx_url)
        if resp.status_code != 200:
            return None
        html_text = resp.text

    items, title = _extract_all_og_media(html_text)
    if not items:
        return None

    # If video(s) are present, prefer video(s) over preview thumbnail og:image
    videos = [(u, True) for u, is_vid in items if is_vid]
    chosen = videos if videos else items
    paths = _download_media_list(chosen, output_dir, title or "Reddit", on_progress=on_progress, cancel_check=cancel_check)
    return paths, title or "Reddit"


def _try_reddit_json_fallback(
    resolved_url: str,
    output_dir: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[tuple[list[str], str]]:
    parsed = urlparse(resolved_url)
    if "reddit.com" not in (parsed.hostname or "").lower():
        return None

    json_url = urlunparse(parsed._replace(query="", path=parsed.path.rstrip("/") + ".json"))
    with httpx.Client(follow_redirects=True, timeout=15.0, headers=DEFAULT_HEADERS) as client:
        resp = client.get(json_url)
        resp.raise_for_status()
        payload = resp.json()

    if not isinstance(payload, list) or not payload:
        return None
    post_data = payload[0]["data"]["children"][0]["data"]
    title = post_data.get("title") or "reddit_media"

    # Gallery posts (multiple images)
    media_meta = post_data.get("media_metadata") or {}
    if isinstance(media_meta, dict) and media_meta:
        items: list[tuple[str, bool]] = []
        for entry in media_meta.values():
            s_obj = entry.get("s") or {}
            img_url = html.unescape(s_obj.get("u") or s_obj.get("gif") or "")
            if img_url.startswith("http"):
                items.append((img_url, False))
        if items:
            paths = _download_media_list(items, output_dir, title, on_progress=on_progress, cancel_check=cancel_check)
            return paths, title

    direct_url = post_data.get("url_overridden_by_dest") or post_data.get("url") or ""
    if re.search(r"\.(jpg|jpeg|png|webp|gif|mp4)(\?.*)?$", direct_url, re.IGNORECASE):
        is_vid = direct_url.lower().endswith(".mp4")
        paths = _download_media_list([(direct_url, is_vid)], output_dir, title, on_progress=on_progress, cancel_check=cancel_check)
        return paths, title

    return None


def _extract_instagram_embed_media(html_text: str) -> tuple[list[tuple[str, bool]], str]:
    """
    Parse Instagram's /embed/captioned/ HTML to extract all carousel slides
    (full-res display_url / video_url) and title, avoiding cropped og:image.
    """
    if not html_text:
        return [], ""

    # Extract profile name & post caption from embed HTML for clean filenames
    profile_name = ""
    m_user = re.search(r'class=["\'][^"\']*UsernameText[^"\']*["\'][^>]*>([^<]+)<', html_text)
    if m_user:
        profile_name = html.unescape(m_user.group(1)).strip()

    caption_text = ""
    m_cap = re.search(r'class=["\'][^"\']*Caption["\'][^>]*>(.*?)</div>', html_text, re.S)
    if m_cap:
        raw_cap = html.unescape(re.sub(r"<[^>]+>", " ", m_cap.group(1)))
        raw_cap = " ".join(raw_cap.split()).strip()
        if profile_name and raw_cap.lower().startswith(profile_name.lower()):
            raw_cap = raw_cap[len(profile_name):].strip(" :-·")
        # Remove trailing "View all X comments" / metadata if present
        raw_cap = re.split(r"\bView all \d+ comments\b", raw_cap, maxsplit=1)[0].strip()
        caption_text = raw_cap[:80].strip()

    def _clean_ig_url(raw_u: str) -> str:
        u = str(raw_u or "").strip()
        while "\\/" in u:
            u = u.replace("\\/", "/")
        u = u.replace("\\u0026", "&").replace("\\u0025", "%")
        return html.unescape(u)

    # Unescape both JS-escaped JSON (\\\"display_url\\\":...) and normal JSON
    base_unesc = html_text.replace("\\\\/", "/").replace("\\/", "/")
    candidates_text = [
        base_unesc,
        base_unesc.replace('\\"', '"'),
    ]
    media: list[tuple[str, bool]] = []
    seen: set[str] = set()
    title = ""
    if profile_name and caption_text:
        title = f"{profile_name} - {caption_text}"
    elif profile_name:
        title = profile_name
    elif caption_text:
        title = caption_text

    for text in candidates_text:
        if not title:
            m_owner = re.search(r'"username"\s*:\s*"([^"]+)"', text)
            if m_owner:
                title = m_owner.group(1)

        # Try parsing shortcode_media JSON object cleanly
        k = '"shortcode_media":'
        idx = text.find(k)
        if idx >= 0:
            brace = text.find("{", idx + len(k))
            if brace >= 0:
                try:
                    obj, _ = json.JSONDecoder().raw_decode(text[brace:])
                    if isinstance(obj, dict):
                        edges = ((obj.get("edge_sidecar_to_children") or {}).get("edges")) or []
                        nodes = [e.get("node") for e in edges if isinstance(e, dict) and isinstance(e.get("node"), dict)]
                        if not nodes:
                            nodes = [obj]
                        for node in nodes:
                            if node.get("is_video") and node.get("video_url"):
                                u = _clean_ig_url(node["video_url"])
                                if u.startswith("http") and u not in seen:
                                    seen.add(u)
                                    media.append((u, True))
                            else:
                                res_list = [r for r in (node.get("display_resources") or []) if isinstance(r, dict) and r.get("src")]
                                best_res = max(res_list, key=lambda r: int(r.get("config_width") or 0))["src"] if res_list else ""
                                u = _clean_ig_url(node.get("display_url") or best_res)
                                if u.startswith("http") and u not in seen:
                                    seen.add(u)
                                    media.append((u, False))
                        if media:
                            return media, title
                except Exception:
                    pass

        # Regex fallback if full JSON decode failed
        for v_url in re.findall(r'"video_url"\s*:\s*"(https?://[^"]+)"', text):
            u = _clean_ig_url(v_url)
            if u not in seen:
                seen.add(u)
                media.append((u, True))
        for d_url in re.findall(r'"display_url"\s*:\s*"(https?://[^"]+)"', text):
            u = _clean_ig_url(d_url)
            if "s150x150" in u or "t51.82787-19" in u:
                continue
            if u not in seen:
                seen.add(u)
                media.append((u, False))
        if media:
            return media, title

    return [], title


def _try_instagram_embed_fallback(
    resolved_url: str,
    target_dir: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[tuple[list[str], str]]:
    """Extract all full-resolution images/videos from an Instagram post via /embed/captioned/."""
    m = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", resolved_url)
    if not m:
        return None
    shortcode = m.group(1)
    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    try:
        resp = httpx.get(
            embed_url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15.0,
            follow_redirects=True,
        )
        if resp.status_code != 200 or not resp.text:
            return None
        media, title = _extract_instagram_embed_media(resp.text)
        if not media:
            return None
        paths = _download_media_list(
            media,
            target_dir,
            title or f"instagram_{shortcode}",
            on_progress=on_progress,
            cancel_check=cancel_check,
        )
        if paths:
            return paths, (title or f"Instagram {shortcode}")
    except DownloadCancelledError:
        raise
    except Exception:
        return None
    return None


def _try_html_media_fallback(
    resolved_url: str,
    output_dir: str,
    headers: Optional[dict] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Optional[tuple[list[str], str]]:
    with httpx.Client(follow_redirects=True, timeout=20.0, headers=headers or DEFAULT_HEADERS) as client:
        resp = client.get(resolved_url)
        resp.raise_for_status()
        items, title = _extract_all_og_media(resp.text)
        if not items:
            media_url, single_title, is_video = _extract_media_from_html(resp.text)
            if media_url:
                items = [(media_url, is_video)]
                title = title or single_title

    if not items:
        return None

    paths = _download_media_list(
        items,
        output_dir,
        title or detect_platform(resolved_url),
        on_progress=on_progress,
        cancel_check=cancel_check,
    )
    return paths, title or os.path.basename(paths[0])


def _load_httpx_cookies_for_domain(url: str) -> dict[str, str]:
    """Load non-expired Netscape cookies matching url's host (never logged)."""
    cookie_path = get_cookies_file()
    if not cookie_path:
        return {}
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return {}
    out: dict[str, str] = {}
    try:
        for line in Path(cookie_path).read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            dom = parts[0].lstrip(".").lower()
            if host == dom or host.endswith("." + dom):
                out[parts[5]] = parts[6]
    except Exception:
        pass
    return out


def _detect_direct_media_candidate(
    resolved_url: str,
    platform: str,
    diagnostics: Optional[ExtractionDiagnostics] = None,
) -> Optional[MediaCandidate]:
    """Detect direct image, video, or streaming manifest URLs via extension or HTTP Content-Type."""
    ext = infer_extension_from_url(resolved_url)
    if ext in IMAGE_EXTENSIONS:
        c = MediaCandidate(
            media_id=make_media_id(resolved_url, "image", 1),
            media_type="image",
            url=resolved_url,
            thumbnail_url=resolved_url,
            mime_type=infer_mime_from_extension(ext),
            extension=ext,
            source_platform=platform,
            carousel_index=1,
            extraction_method="direct_url_ext",
        )
        if diagnostics:
            diagnostics.add_stage("direct_url", "extension", "image", 1, c.mime_type)
        return c
    if ext in VIDEO_EXTENSIONS:
        c = MediaCandidate(
            media_id=make_media_id(resolved_url, "video", 1),
            media_type="video",
            url=resolved_url,
            mime_type=infer_mime_from_extension(ext),
            extension=ext,
            source_platform=platform,
            carousel_index=1,
            extraction_method="direct_url_ext",
        )
        if diagnostics:
            diagnostics.add_stage("direct_url", "extension", "video", 1, c.mime_type)
        return c

    # Probe Content-Type via HEAD for extensionless direct media URLs on generic hosts
    if platform not in ("YouTube", "Threads", "Instagram", "Facebook", "X (Twitter)", "Reddit", "TikTok"):
        try:
            with httpx.Client(follow_redirects=True, timeout=10.0, headers=DEFAULT_HEADERS) as client:
                resp = client.head(resolved_url)
                ctype = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                mime_ext = extension_from_mime(ctype)
                if ctype.startswith("image/") and mime_ext:
                    c = MediaCandidate(
                        media_id=make_media_id(resolved_url, "image", 1),
                        media_type="image",
                        url=str(resp.url),
                        thumbnail_url=str(resp.url),
                        mime_type=ctype,
                        extension=mime_ext,
                        source_platform=platform,
                        carousel_index=1,
                        extraction_method="direct_http_head",
                    )
                    if diagnostics:
                        diagnostics.add_stage("direct_head", "http_head", "image", 1, ctype, http_status=resp.status_code)
                    return c
                if (ctype.startswith("video/") or mime_ext in STREAMING_EXTENSIONS) and mime_ext:
                    c = MediaCandidate(
                        media_id=make_media_id(resolved_url, "video", 1),
                        media_type="video",
                        url=str(resp.url),
                        mime_type=ctype,
                        extension=mime_ext,
                        source_platform=platform,
                        carousel_index=1,
                        extraction_method="direct_http_head",
                    )
                    if diagnostics:
                        diagnostics.add_stage("direct_head", "http_head", "video", 1, ctype, http_status=resp.status_code)
                    return c
        except Exception:
            pass
    return None


def _extract_threads_candidates(
    resolved_url: str,
    cookies_browser: str = "",
    diagnostics: Optional[ExtractionDiagnostics] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> tuple[list[MediaCandidate], str, str]:
    """
    Unified Threads extraction pipeline shared by both download_media() and extract_media_items().
    Returns (candidates, title, error_message).
    """
    post_id = extract_threads_post_id(resolved_url)
    cookies = _load_httpx_cookies_for_domain(resolved_url)
    if diagnostics:
        diagnostics.auth_status = "cookies_present" if cookies else "anonymous"

    # Stage 1: Fetch with FB_CRAWLER_HEADERS (returns embedded JSON for public posts)
    if on_status:
        on_status("Extracting Threads post metadata...")
    html_text = ""
    http_status: Optional[int] = None
    try:
        with httpx.Client(follow_redirects=True, timeout=18.0, headers=FB_CRAWLER_HEADERS, cookies=cookies or None) as client:
            resp = client.get(resolved_url)
            http_status = resp.status_code
            if resp.status_code == 200 and resp.text:
                html_text = resp.text
                cands, title = parse_threads_embedded_json(
                    html_text, post_id=post_id, method="threads_embedded_json"
                )
                if cands:
                    if diagnostics:
                        diagnostics.add_stage(
                            "threads_http_json", "fb_crawler_embedded_json", "mixed", len(cands), http_status=http_status
                        )
                    return cands, title, ""
    except Exception as exc:
        if diagnostics:
            diagnostics.add_stage("threads_http_json", "fb_crawler_embedded_json", "mixed", 0, error=str(exc))

    # Stage 2: Headless CDP with persistent Chromium profile (handles auth-gated, dynamic, & mixed carousels)
    if on_status:
        on_status("Rendering Threads post in headless browser...")
    try:
        data = asyncio.run(_cdp_extract_dom_media(resolved_url, cookies_browser=cookies_browser))
    except Exception as exc:
        if diagnostics:
            diagnostics.failure_stage = "cdp_extract"
            diagnostics.add_stage("threads_cdp", "cdp_dom", "mixed", 0, error=str(exc))
        return [], "Threads", f"Threads browser extraction failed: {exc}"

    if data.get("error"):
        if diagnostics:
            diagnostics.failure_stage = "cdp_extract"
            diagnostics.add_stage("threads_cdp", "cdp_dom", "mixed", 0, error=str(data["error"]))
        return [], data.get("title") or "Threads", str(data["error"])

    title = data.get("title") or "Threads"
    rich = data.get("rich_items") or []
    cands: list[MediaCandidate] = []
    if rich:
        for idx, r in enumerate(rich, start=1):
            u = str(r.get("url") or "")
            if not u.startswith(("http://", "https://")):
                continue
            mtype = "video" if r.get("is_video") else "image"
            ext = r.get("extension") or infer_extension_from_url(u) or (".mp4" if mtype == "video" else ".jpg")
            cands.append(
                MediaCandidate(
                    media_id=r.get("media_id") or make_media_id(u, mtype, idx),
                    media_type=mtype,
                    url=u,
                    thumbnail_url=r.get("thumb_url") or (None if mtype == "video" else u),
                    mime_type=r.get("mime_type") or infer_mime_from_extension(ext),
                    extension=ext,
                    width=r.get("width"),
                    height=r.get("height"),
                    resolution=r.get("resolution"),
                    source_platform="Threads",
                    post_id=r.get("post_id") or post_id,
                    carousel_index=int(r.get("index") or idx),
                    extraction_method=r.get("extraction_method") or "cdp_threads_graphql",
                )
            )
    else:
        ordered = data.get("ordered_items")
        pairs = (
            [(str(u), bool(is_v)) for u, is_v in ordered if str(u).startswith("http")]
            if isinstance(ordered, list) and ordered
            else [(v, True) for v in (data.get("videos") or []) if str(v).startswith("http")]
            + [(im, False) for im in (data.get("imgs") or []) if str(im).startswith("http")]
        )
        for idx, (u, is_v) in enumerate(pairs, start=1):
            mtype = "video" if is_v else "image"
            ext = infer_extension_from_url(u) or (".mp4" if is_v else ".jpg")
            cands.append(
                MediaCandidate(
                    media_id=make_media_id(u, mtype, idx),
                    media_type=mtype,
                    url=u,
                    thumbnail_url=None if is_v else u,
                    mime_type=infer_mime_from_extension(ext),
                    extension=ext,
                    source_platform="Threads",
                    post_id=post_id,
                    carousel_index=idx,
                    extraction_method="cdp_dom",
                )
            )

    cands = deduplicate_candidates(cands)
    if cands:
        if diagnostics:
            diagnostics.add_stage("threads_cdp", "cdp_extract", "mixed", len(cands), http_status=http_status)
        return cands, title, ""

    # Stage 3: Check for login wall / unavailable post and attempt auto-login once if saved
    auth_req, diag_msg = classify_threads_page_error((data.get("text") or "") + "\n" + html_text)
    if auth_req:
        if auto_login_with_credentials("Threads", preferred_browser=cookies_browser):
            try:
                data2 = asyncio.run(_cdp_extract_dom_media(resolved_url, cookies_browser=cookies_browser))
                rich2 = data2.get("rich_items") or []
                if rich2:
                    cands2 = [
                        MediaCandidate(
                            media_id=r.get("media_id") or make_media_id(r["url"], "video" if r.get("is_video") else "image", i),
                            media_type="video" if r.get("is_video") else "image",
                            url=r["url"],
                            thumbnail_url=r.get("thumb_url"),
                            mime_type=r.get("mime_type"),
                            extension=r.get("extension"),
                            width=r.get("width"),
                            height=r.get("height"),
                            source_platform="Threads",
                            post_id=post_id,
                            carousel_index=i,
                            extraction_method="cdp_threads_autologin",
                        )
                        for i, r in enumerate(rich2, start=1)
                        if r.get("url")
                    ]
                    if cands2:
                        return deduplicate_candidates(cands2), data2.get("title") or title, ""
            except Exception:
                pass
        if diagnostics:
            diagnostics.authentication_required = True
            diagnostics.auth_status = "login_required"
            diagnostics.failure_stage = "auth_required"
        return [], title, diag_msg

    if diag_msg:
        if diagnostics:
            diagnostics.failure_stage = "unavailable"
        return [], title, diag_msg

    # Stage 4: Last-resort HTML/OG media detection (only if embedded JSON & CDP found nothing)
    if html_text:
        og_cands, og_title = detect_html_media_candidates(html_text, resolved_url, platform="Threads", post_id=post_id)
        if og_cands:
            return og_cands, og_title or title, ""

    if diagnostics:
        diagnostics.failure_stage = "no_media_found"
    return [], title, "Could not find downloadable image or video media on this Threads post."


def _collect_ytdlp_paths(ydl, info: dict, preset: dict, downloaded_files: list[str]) -> list[str]:
    paths: list[str] = []
    entries = info.get("entries") if isinstance(info, dict) else None
    items = entries if isinstance(entries, list) and entries else ([info] if isinstance(info, dict) else [])

    for entry in items:
        if not isinstance(entry, dict):
            continue
        req = entry.get("requested_downloads") or []
        for r in req:
            fp = r.get("filepath")
            if fp and fp not in paths:
                paths.append(fp)
        if not req:
            fp = ydl.prepare_filename(entry)
            if fp and fp not in paths:
                paths.append(fp)

    if not paths:
        paths = list(dict.fromkeys(downloaded_files))

    if preset.get("audio_only"):
        codec = preset.get("audio_codec", "mp3")
        updated: list[str] = []
        for p in paths:
            alt = os.path.splitext(p)[0] + f".{codec}"
            updated.append(alt if os.path.exists(alt) else p)
        paths = updated

    return paths


def download_media(
    raw_url: str,
    output_dir: Optional[str] = None,
    format_key: str = "best_mp4",
    cookies_browser: Optional[str] = None,
    on_status: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> DownloadResult:
    """
    Download media (single or multi-item carousels/galleries) from YouTube, Facebook,
    Instagram, Threads, X, Reddit, and any yt-dlp-supported site, resolving /share/
    and shortener links first.
    """
    cleaned = clean_input_url(raw_url)
    if not cleaned:
        return DownloadResult(
            success=False,
            platform="Web",
            original_url=raw_url,
            resolved_url="",
            error="Please paste a valid media URL.",
        )

    target_dir = output_dir or default_download_dir()
    os.makedirs(target_dir, exist_ok=True)

    if on_status:
        on_status("Resolving link...")
    resolved_url = resolve_media_url(cleaned)
    platform = detect_platform(resolved_url)

    if cancel_check and cancel_check():
        return DownloadResult(
            success=False,
            platform=platform,
            original_url=cleaned,
            resolved_url=resolved_url,
            error="Download cancelled.",
        )

    preset = FORMAT_PRESETS.get(format_key, FORMAT_PRESETS["best_mp4"])

    # Threads is not supported by yt-dlp — use unified Threads extraction engine
    if platform == "Threads":
        diag = ExtractionDiagnostics(platform=platform, original_url=cleaned, resolved_url=resolved_url)
        try:
            cands, title, err = _extract_threads_candidates(
                resolved_url,
                cookies_browser=cookies_browser or "",
                diagnostics=diag,
                on_status=on_status,
            )
            diag.finalize_counts(cands)
            if not cands:
                return DownloadResult(
                    success=False,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=title,
                    error=err or "Could not find downloadable media on this Threads post.",
                    diagnostics=diag,
                )
            paths = _download_candidates(
                cands, target_dir, title or "Threads", on_progress=on_progress, cancel_check=cancel_check
            )
            return DownloadResult(
                success=True,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                title=title,
                file_paths=paths,
                diagnostics=diag,
            )
        except DownloadCancelledError:
            return DownloadResult(
                success=False,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                error="Download cancelled.",
                diagnostics=diag,
            )
        except Exception as exc:
            return DownloadResult(
                success=False,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                error=f"Could not extract Threads media: {exc}",
                diagnostics=diag,
            )

    # Direct image/video/manifest URLs (when not a video-only audio preset)
    if not preset.get("audio_only"):
        direct_cand = _detect_direct_media_candidate(resolved_url, platform)
        if direct_cand is not None:
            try:
                title = os.path.splitext(os.path.basename(urlparse(resolved_url).path))[0] or platform
                paths = _download_candidates(
                    [direct_cand], target_dir, title, on_progress=on_progress, cancel_check=cancel_check
                )
                return DownloadResult(
                    success=True,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=title,
                    file_paths=paths,
                )
            except DownloadCancelledError:
                return DownloadResult(
                    success=False,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    error="Download cancelled.",
                )
            except Exception:
                pass

    # Build yt-dlp options
    downloaded_files: list[str] = []

    def _hook(d: dict):
        if cancel_check and cancel_check():
            raise DownloadCancelledError("Download cancelled by user.")
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = (done / total * 100.0) if total else 0.0
            speed = d.get("_speed_str", "").strip()
            eta = d.get("_eta_str", "").strip()
            parts = [f"{pct:.1f}%"]
            if speed:
                parts.append(speed)
            if eta:
                parts.append(f"ETA {eta}")
            if on_progress:
                on_progress(pct, "Downloading: " + " • ".join(parts))
        elif status == "finished":
            fname = d.get("filename")
            if fname:
                downloaded_files.append(fname)
            if on_progress:
                on_progress(100.0, "Processing / merging media...")

    class _SilentYtdlpLogger:
        def debug(self, msg):
            pass

        def warning(self, msg):
            pass

        def error(self, msg):
            pass

    # For Instagram /p/ posts, try /embed/captioned/ first so carousels & profile+caption
    # filenames work immediately without yt-dlp Chrome cookie-lock/DPAPI stderr noise.
    if platform == "Instagram" and "/p/" in resolved_url:
        try:
            if on_status:
                on_status("Extracting Instagram post media...")
            ig_embed = _try_instagram_embed_fallback(
                resolved_url,
                target_dir,
                on_progress=on_progress,
                cancel_check=cancel_check,
            )
            if ig_embed:
                paths, title = ig_embed
                return DownloadResult(
                    success=True,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=title,
                    file_paths=paths,
                )
        except DownloadCancelledError:
            return DownloadResult(
                success=False,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                error="Download cancelled.",
            )
        except Exception:
            pass

    ydl_opts: dict = {
        "format": preset["format"],
        "outtmpl": os.path.join(target_dir, "%(title).120B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _SilentYtdlpLogger(),
        "progress_hooks": [_hook],
        "http_headers": DEFAULT_HEADERS,
        "retries": 3,
        "fragment_retries": 3,
    }

    ffmpeg_path = _find_ffmpeg()
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = ffmpeg_path

    if preset.get("merge_output_format"):
        ydl_opts["merge_output_format"] = preset["merge_output_format"]

    if preset.get("audio_only"):
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": preset.get("audio_codec", "mp3"),
                "preferredquality": "192",
            }
        ]

    if cookies_browser and cookies_browser.lower() != "none":
        ydl_opts["cookiesfrombrowser"] = (cookies_browser.lower(),)
    else:
        cookie_file = get_cookies_file()
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file

    # Primary path: yt-dlp (with automatic retry without locked browser DB if cookie copy fails)
    try:
        import yt_dlp

        if on_status:
            on_status(f"Fetching {platform} media info...")

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(resolved_url, download=True)
                title = (info or {}).get("title") or platform
                paths = _collect_ytdlp_paths(ydl, info or {}, preset, downloaded_files)

                return DownloadResult(
                    success=True,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=title,
                    file_paths=paths,
                )
        except Exception as first_err:
            err_low = str(first_err).lower()
            if "cookiesfrombrowser" in ydl_opts and ("cookie" in err_low or "database" in err_low):
                ydl_opts.pop("cookiesfrombrowser", None)
                cookie_file = get_cookies_file()
                if cookie_file:
                    ydl_opts["cookiefile"] = cookie_file
                downloaded_files.clear()
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(resolved_url, download=True)
                    title = (info or {}).get("title") or platform
                    paths = _collect_ytdlp_paths(ydl, info or {}, preset, downloaded_files)
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )
            raise

    except DownloadCancelledError:
        return DownloadResult(
            success=False,
            platform=platform,
            original_url=cleaned,
            resolved_url=resolved_url,
            error="Download cancelled.",
        )
    except Exception as ydl_err:
        # Fallbacks for carousels, image posts, and auth-gated Reddit posts
        try:
            if platform == "Reddit":
                if on_status:
                    on_status("Trying Reddit media fallback...")
                vx = _try_reddit_vx_fallback(
                    resolved_url, target_dir, on_progress=on_progress, cancel_check=cancel_check
                )
                if vx:
                    paths, title = vx
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )
                rd = _try_reddit_json_fallback(
                    resolved_url, target_dir, on_progress=on_progress, cancel_check=cancel_check
                )
                if rd:
                    paths, title = rd
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )

            if platform == "Instagram":
                if on_status:
                    on_status("Extracting Instagram post media...")
                ig_embed = _try_instagram_embed_fallback(
                    resolved_url,
                    target_dir,
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                )
                if ig_embed:
                    paths, title = ig_embed
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )

                if on_status:
                    on_status("Extracting Instagram images/carousel...")
                paths, title, cdp_err = _try_browser_dom_fallback(
                    resolved_url,
                    target_dir,
                    platform,
                    cookies_browser=cookies_browser or "",
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                )
                if paths:
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )

            if platform == "X (Twitter)":
                if on_status:
                    on_status("Trying X/Twitter image fallback...")
                fx_url = urlunparse(urlparse(resolved_url)._replace(netloc="fxtwitter.com"))
                fx = _try_html_media_fallback(
                    fx_url, target_dir, headers=BOT_HEADERS, on_progress=on_progress, cancel_check=cancel_check
                )
                if fx:
                    paths, title = fx
                    return DownloadResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        file_paths=paths,
                    )

            if on_status:
                on_status("Trying direct media fallback...")
            fb = _try_html_media_fallback(
                resolved_url, target_dir, headers=FB_CRAWLER_HEADERS, on_progress=on_progress, cancel_check=cancel_check
            )
            if fb:
                paths, title = fb
                return DownloadResult(
                    success=True,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=title,
                    file_paths=paths,
                )
        except DownloadCancelledError:
            return DownloadResult(
                success=False,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                error="Download cancelled.",
            )
        except Exception:
            pass

        return DownloadResult(
            success=False,
            platform=platform,
            original_url=cleaned,
            resolved_url=resolved_url,
            error=str(ydl_err),
        )


def extract_media_items(
    raw_url: str,
    cookies_browser: Optional[str] = None,
) -> ExtractionResult:
    """
    Extract media items (images & videos) and metadata from a post URL without
    downloading files to disk yet, enabling in-chat preview + on-demand download.
    """
    cleaned = clean_input_url(raw_url)
    if not cleaned:
        return ExtractionResult(
            success=False,
            platform="Web",
            original_url=raw_url,
            resolved_url="",
            error="Please provide a valid media URL.",
        )

    resolved_url = resolve_media_url(cleaned)
    platform = detect_platform(resolved_url)
    diag = ExtractionDiagnostics(platform=platform, original_url=cleaned, resolved_url=resolved_url)

    # 0. Direct image/video/manifest URLs
    direct_cand = _detect_direct_media_candidate(resolved_url, platform, diagnostics=diag)
    if direct_cand is not None:
        diag.finalize_counts([direct_cand])
        title = os.path.splitext(os.path.basename(urlparse(resolved_url).path))[0] or platform
        return ExtractionResult(
            success=True,
            platform=platform,
            original_url=cleaned,
            resolved_url=resolved_url,
            title=title,
            items=[ExtractedMediaItem.from_candidate(direct_cand)],
            diagnostics=diag,
        )

    # 1. Threads: unified embedded JSON + CDP extraction
    if platform == "Threads":
        cands, title, err = _extract_threads_candidates(
            resolved_url,
            cookies_browser=cookies_browser or "",
            diagnostics=diag,
        )
        diag.finalize_counts(cands)
        if cands:
            return ExtractionResult(
                success=True,
                platform=platform,
                original_url=cleaned,
                resolved_url=resolved_url,
                title=title or platform,
                items=[ExtractedMediaItem.from_candidate(c) for c in cands],
                diagnostics=diag,
            )
        return ExtractionResult(
            success=False,
            platform=platform,
            original_url=cleaned,
            resolved_url=resolved_url,
            title=title or platform,
            error=err or "Could not extract media items from Threads.",
            diagnostics=diag,
        )

    # 2. Instagram: try /embed/captioned/ first for /p/ posts, then authenticated CDP
    if platform == "Instagram":
        m_sc = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", resolved_url)
        if m_sc and "/p/" in resolved_url:
            try:
                embed_url = f"https://www.instagram.com/p/{m_sc.group(1)}/embed/captioned/"
                resp = httpx.get(
                    embed_url,
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=15.0,
                    follow_redirects=True,
                )
                if resp.status_code == 200 and resp.text:
                    pairs, title = _extract_instagram_embed_media(resp.text)
                    if pairs:
                        items = [
                            ExtractedMediaItem(url=u, is_video=is_v, thumb_url=("" if is_v else u), index=i)
                            for i, (u, is_v) in enumerate(pairs, start=1)
                        ]
                        return ExtractionResult(
                            success=True,
                            platform=platform,
                            original_url=cleaned,
                            resolved_url=resolved_url,
                            title=title or f"Instagram {m_sc.group(1)}",
                            items=items,
                        )
            except Exception:
                pass

        try:
            data = asyncio.run(_cdp_extract_dom_media(resolved_url, cookies_browser=cookies_browser or ""))
            if data.get("error") and "/stories/" in resolved_url:
                return ExtractionResult(
                    success=False,
                    platform=platform,
                    original_url=cleaned,
                    resolved_url=resolved_url,
                    title=data.get("title") or platform,
                    error=str(data["error"]),
                )
            if not data.get("error"):
                title = data.get("title") or platform
                rich = data.get("rich_items") or []
                if rich:
                    items = [
                        ExtractedMediaItem(
                            url=r["url"],
                            is_video=bool(r.get("is_video")),
                            thumb_url=r.get("thumb_url") or ("" if r.get("is_video") else r["url"]),
                            index=int(r.get("index") or idx),
                        )
                        for idx, r in enumerate(rich, start=1)
                        if r.get("url")
                    ]
                    if items:
                        return ExtractionResult(
                            success=True,
                            platform=platform,
                            original_url=cleaned,
                            resolved_url=resolved_url,
                            title=title,
                            items=items,
                        )
                ordered = data.get("ordered_items")
                if isinstance(ordered, list) and ordered:
                    items = [
                        ExtractedMediaItem(url=str(u), is_video=bool(is_v), thumb_url=("" if is_v else str(u)), index=i)
                        for i, (u, is_v) in enumerate(ordered, start=1)
                        if str(u).startswith("http")
                    ]
                else:
                    vids = [(v, True) for v in (data.get("videos") or []) if str(v).startswith("http")]
                    imgs = [(im, False) for im in (data.get("imgs") or []) if str(im).startswith("http")]
                    items = [
                        ExtractedMediaItem(url=u, is_video=is_v, thumb_url=("" if is_v else u), index=i)
                        for i, (u, is_v) in enumerate(vids + imgs, start=1)
                    ]
                if items:
                    return ExtractionResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title,
                        items=items,
                    )
        except Exception:
            pass

    # 2. Try yt-dlp extract_info(download=False) for video/carousel platforms
    try:
        import yt_dlp

        class _SilentLogger:
            def debug(self, msg): pass
            def warning(self, msg): pass
            def error(self, msg): pass

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "logger": _SilentLogger(),
            "http_headers": DEFAULT_HEADERS,
        }
        cookie_file = get_cookies_file()
        if cookie_file:
            ydl_opts["cookiefile"] = cookie_file
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(resolved_url, download=False)
            if isinstance(info, dict):
                entries = info.get("entries") or [info]
                items: list[ExtractedMediaItem] = []
                for idx, entry in enumerate(entries, start=1):
                    if not isinstance(entry, dict):
                        continue
                    u = entry.get("url") or ""
                    ext = (entry.get("ext") or "").lower()
                    is_v = ext in ("mp4", "webm", "mov", "mkv") or bool(entry.get("vcodec") and entry.get("vcodec") != "none")
                    thumb = entry.get("thumbnail") or ("" if is_v else u)
                    if u.startswith("http"):
                        w = int(entry.get("width") or 0) or None
                        h = int(entry.get("height") or 0) or None
                        dur = float(entry.get("duration") or 0) or None
                        items.append(
                            ExtractedMediaItem(
                                url=u,
                                is_video=is_v,
                                thumb_url=thumb,
                                index=idx,
                                extension=f".{ext}" if ext else None,
                                width=w,
                                height=h,
                                duration=dur,
                                resolution=f"{w}x{h}" if w and h else None,
                                source_platform=platform,
                            )
                        )
                if items:
                    title = info.get("uploader") or info.get("title") or platform
                    return ExtractionResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=str(title),
                        items=items,
                        diagnostics=diag,
                    )
    except Exception as exc:
        diag.add_stage("ytdlp_extract", "yt_dlp", "mixed", 0, error=str(exc))

    # 3. Unified HTML/OG/DOM fallback (extract URLs only, no disk write)
    for hdrs in (FB_CRAWLER_HEADERS, DEFAULT_HEADERS):
        try:
            resp = httpx.get(resolved_url, headers=hdrs, timeout=12.0, follow_redirects=True)
            if resp.status_code == 200 and resp.text:
                cands, title = detect_html_media_candidates(resp.text, str(resp.url), platform=platform)
                if cands:
                    diag.finalize_counts(cands)
                    return ExtractionResult(
                        success=True,
                        platform=platform,
                        original_url=cleaned,
                        resolved_url=resolved_url,
                        title=title or platform,
                        items=[ExtractedMediaItem.from_candidate(c) for c in cands],
                        diagnostics=diag,
                    )
        except Exception:
            continue

    return ExtractionResult(
        success=False,
        platform=platform,
        original_url=cleaned,
        resolved_url=resolved_url,
        error=f"Could not extract media items from {platform}.",
    )


def download_single_extracted_item(
    url: str,
    is_video: bool,
    title: str,
    index: int,
    total: int,
    output_dir: Optional[str] = None,
) -> str:
    """Download one extracted item to disk using Luna's <profile - caption> naming."""
    target_dir = output_dir or default_download_dir()
    os.makedirs(target_dir, exist_ok=True)
    item_title = f"{title} ({index})" if total > 1 else (title or f"media_{index}")
    default_ext = ".mp4" if is_video else ".jpg"
    return _download_direct_file(url, target_dir, item_title, default_ext)


def download_extracted_batch(
    items: list[dict],
    title: str,
    output_dir: Optional[str] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> list[str]:
    """Download all extracted items to disk in order."""
    target_dir = output_dir or default_download_dir()
    os.makedirs(target_dir, exist_ok=True)
    total = len(items)
    saved: list[str] = []
    for i, it in enumerate(items, start=1):
        url = str(it.get("url") or "")
        if not url:
            continue
        is_v = bool(it.get("is_video"))
        idx = int(it.get("index") or i)
        p = download_single_extracted_item(url, is_v, title, idx, total, output_dir=target_dir)
        saved.append(p)
        if on_progress:
            on_progress(i, total)
    return saved
