"""Unified Image & Video Detection Engines and platform-specific JSON parsers."""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any, Optional
from urllib.parse import parse_qs, urljoin, urlparse

from services.media_models import (
    IMAGE_EXTENSIONS,
    IMAGE_MIME_TO_EXT,
    VIDEO_EXTENSIONS,
    VIDEO_MIME_TO_EXT,
    MediaCandidate,
    make_media_id,
)

_UI_ASSET_SUBSTRINGS = (
    "rsrc.php",
    "static.cdninstagram.com/rsrc",
    "t51.82787-19",
    "t51.2885-19",
    "s150x150",
    "s100x100",
    "s64x64",
    "p50x50",
    "/favicon",
    "sprite",
    "emoji",
    "doubleclick.net",
    "googlesyndication.com",
    "pixel.",
    "/ads/",
)

_LOGIN_WALL_PHRASES = (
    "isn't available to everyone",
    "log in to see",
    "log in to continue",
    "sign in to",
    "create an account",
    "log in or sign up",
    "you must log in",
    "this account is private",
)

_UNAVAILABLE_PHRASES = (
    "sorry, this page isn't available",
    "this post is unavailable",
    "content isn't available right now",
    "page not found",
    "this thread has been deleted",
)


def clean_media_url(raw_url: str) -> str:
    """Unescape JSON/HTML-encoded media URLs."""
    u = str(raw_url or "").strip()
    while "\\/" in u:
        u = u.replace("\\/", "/")
    u = u.replace("\\u0026", "&").replace("\\u0025", "%").replace("\\u003d", "=")
    return html.unescape(u)


def infer_extension_from_url(url: str) -> Optional[str]:
    path = urlparse(url).path or ""
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTENSIONS or ext in VIDEO_EXTENSIONS:
        return ext
    # Check common query hints (e.g., ?format=jpg or ?fm=webp)
    qs = parse_qs(urlparse(url).query)
    for key in ("format", "fm", "ext"):
        vals = qs.get(key)
        if vals:
            cand = "." + vals[0].lower().lstrip(".")
            if cand in IMAGE_EXTENSIONS or cand in VIDEO_EXTENSIONS:
                return cand
    return None


def infer_mime_from_extension(ext: Optional[str]) -> Optional[str]:
    if not ext:
        return None
    ext_l = ext.lower()
    for mime, mapped_ext in IMAGE_MIME_TO_EXT.items():
        if mapped_ext == ext_l:
            return mime
    if ext_l == ".jpeg":
        return "image/jpeg"
    for mime, mapped_ext in VIDEO_MIME_TO_EXT.items():
        if mapped_ext == ext_l:
            return mime
    return None


def extension_from_mime(mime_type: Optional[str]) -> Optional[str]:
    if not mime_type:
        return None
    base = mime_type.split(";", 1)[0].strip().lower()
    if base in IMAGE_MIME_TO_EXT:
        return IMAGE_MIME_TO_EXT[base]
    if base in VIDEO_MIME_TO_EXT:
        return VIDEO_MIME_TO_EXT[base]
    return None


def is_avatar_or_ui_asset(url: str, width: Optional[int] = None, height: Optional[int] = None) -> bool:
    """Return True if URL or dimensions strongly indicate an avatar, icon, sprite, or ad."""
    low = (url or "").lower()
    if not low.startswith(("http://", "https://")):
        return True
    if any(tok in low for tok in _UI_ASSET_SUBSTRINGS):
        return True
    if width is not None and height is not None:
        if width > 0 and height > 0 and max(width, height) < 120:
            return True
    return False


def parse_srcset_best(srcset: str, base_url: str = "") -> Optional[str]:
    """Select the highest-resolution URL from an HTML srcset attribute."""
    if not srcset:
        return None
    best_url: Optional[str] = None
    best_score = -1.0
    for part in srcset.split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        raw_u = tokens[0].strip()
        if raw_u.startswith("data:"):
            continue
        if base_url and not raw_u.startswith(("http://", "https://")):
            raw_u = urljoin(base_url, raw_u)
        score = 1.0
        if len(tokens) > 1:
            desc = tokens[1].lower()
            m_w = re.match(r"^(\d+)w$", desc)
            m_x = re.match(r"^(\d+(?:\.\d+)?)x$", desc)
            if m_w:
                score = float(m_w.group(1))
            elif m_x:
                score = float(m_x.group(1)) * 1000.0
        if score > best_score and raw_u.startswith(("http://", "https://")):
            best_score = score
            best_url = raw_u
    return best_url


def _extract_meta_tags(html_text: str) -> list[tuple[str, str]]:
    """Extract (property_or_name, content) pairs regardless of attribute ordering."""
    results: list[tuple[str, str]] = []
    for tag in re.findall(r"<meta\b[^>]*>", html_text or "", re.IGNORECASE):
        m_key = re.search(r'(?:property|name)\s*=\s*["\']([^"\']+)["\']', tag, re.IGNORECASE)
        m_val = re.search(r'content\s*=\s*["\']([^"\']+)["\']', tag, re.IGNORECASE)
        if m_key and m_val:
            results.append((m_key.group(1).strip().lower(), clean_media_url(m_val.group(1))))
    return results


def extract_html_title(html_text: str) -> str:
    """Extract og:title, twitter:title, or <title> from HTML."""
    for key, val in _extract_meta_tags(html_text):
        if key in ("og:title", "twitter:title") and val:
            return val.strip()
    m_t = re.search(r"<title[^>]*>(.*?)</title>", html_text or "", re.IGNORECASE | re.S)
    if m_t:
        return html.unescape(" ".join(m_t.group(1).split())).strip()
    return ""


def detect_html_media_candidates(
    html_text: str,
    base_url: str,
    platform: str = "Web",
    post_id: Optional[str] = None,
) -> tuple[list[MediaCandidate], str]:
    """
    Unified HTML Image + Video Detection Engine:
    - OpenGraph & Twitter meta tags
    - <video> / <source> elements
    - <img> (src, srcset, data-src) and <picture><source>
    - CSS background-image: url(...)
    Suppresses video thumbnails from being emitted as standalone image candidates.
    """
    if not html_text:
        return [], ""

    title = extract_html_title(html_text)
    metas = _extract_meta_tags(html_text)

    video_urls: list[str] = []
    image_urls: list[str] = []
    og_thumb: Optional[str] = None

    for key, val in metas:
        if not val.startswith(("http://", "https://")):
            continue
        if key in ("og:video", "og:video:secure_url", "og:video:url", "twitter:player:stream"):
            if val not in video_urls:
                video_urls.append(val)
        elif key in ("og:image", "og:image:secure_url", "og:image:url", "twitter:image", "twitter:image:src"):
            if not og_thumb:
                og_thumb = val
            if not is_avatar_or_ui_asset(val) and val not in image_urls:
                image_urls.append(val)

    # HTML <video> and <source>
    for v_tag in re.findall(r"<video\b[^>]*>.*?</video>|<video\b[^>]*>", html_text, re.IGNORECASE | re.S):
        m_src = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', v_tag, re.IGNORECASE)
        m_poster = re.search(r'\bposter\s*=\s*["\']([^"\']+)["\']', v_tag, re.IGNORECASE)
        poster = clean_media_url(urljoin(base_url, m_poster.group(1))) if m_poster else og_thumb
        if m_src:
            u = clean_media_url(urljoin(base_url, m_src.group(1)))
            if u.startswith(("http://", "https://")) and u not in video_urls:
                video_urls.append(u)
        for s_src in re.findall(r'<source\b[^>]*\bsrc\s*=\s*["\']([^"\']+)["\']', v_tag, re.IGNORECASE):
            u = clean_media_url(urljoin(base_url, s_src))
            if u.startswith(("http://", "https://")) and u not in video_urls:
                video_urls.append(u)
        if poster and not og_thumb:
            og_thumb = poster

    # HTML <img> and <picture><source>
    for img_tag in re.findall(r"<img\b[^>]*>", html_text, re.IGNORECASE):
        m_srcset = re.search(r'\bsrcset\s*=\s*["\']([^"\']+)["\']', img_tag, re.IGNORECASE)
        m_src = re.search(r'\b(?:data-src|src)\s*=\s*["\']([^"\']+)["\']', img_tag, re.IGNORECASE)
        m_w = re.search(r'\bwidth\s*=\s*["\']?(\d+)', img_tag, re.IGNORECASE)
        m_h = re.search(r'\bheight\s*=\s*["\']?(\d+)', img_tag, re.IGNORECASE)
        w = int(m_w.group(1)) if m_w else None
        h = int(m_h.group(1)) if m_h else None

        chosen = parse_srcset_best(m_srcset.group(1), base_url) if m_srcset else None
        if not chosen and m_src:
            raw_s = clean_media_url(m_src.group(1))
            if not raw_s.startswith("data:"):
                chosen = urljoin(base_url, raw_s)
        if chosen and not is_avatar_or_ui_asset(chosen, w, h) and chosen not in image_urls:
            image_urls.append(chosen)

    # CSS background-image: url(...)
    for bg_match in re.findall(r'background-image\s*:\s*url\((["\']?)([^)"\']+)\1\)', html_text, re.IGNORECASE):
        raw_bg = clean_media_url(bg_match[1])
        if raw_bg.startswith("data:"):
            continue
        full_bg = urljoin(base_url, raw_bg)
        if not is_avatar_or_ui_asset(full_bg) and full_bg not in image_urls:
            image_urls.append(full_bg)

    candidates: list[MediaCandidate] = []
    idx = 1
    for v_url in video_urls:
        ext = infer_extension_from_url(v_url) or ".mp4"
        candidates.append(
            MediaCandidate(
                media_id=make_media_id(v_url, "video", idx),
                media_type="video",
                url=v_url,
                thumbnail_url=og_thumb,
                mime_type=infer_mime_from_extension(ext) or "video/mp4",
                extension=ext,
                source_platform=platform,
                post_id=post_id,
                carousel_index=idx,
                extraction_method="html_meta_dom",
            )
        )
        idx += 1

    # Only emit image candidates if no video claimed og_thumb, or for distinct images
    for img_url in image_urls:
        if video_urls and og_thumb and img_url == og_thumb:
            continue
        ext = infer_extension_from_url(img_url) or ".jpg"
        candidates.append(
            MediaCandidate(
                media_id=make_media_id(img_url, "image", idx),
                media_type="image",
                url=img_url,
                thumbnail_url=img_url,
                mime_type=infer_mime_from_extension(ext) or "image/jpeg",
                extension=ext,
                source_platform=platform,
                post_id=post_id,
                carousel_index=idx,
                extraction_method="html_meta_dom",
            )
        )
        idx += 1

    return deduplicate_candidates(candidates), title


def deduplicate_candidates(candidates: list[MediaCandidate]) -> list[MediaCandidate]:
    """
    Deduplicate candidates by canonical URL while preserving order, and suppress
    standalone image candidates that are identical to a video candidate's thumbnail.
    """
    video_thumbs = {
        c.thumbnail_url for c in candidates if c.media_type == "video" and c.thumbnail_url
    }
    seen_urls: set[str] = set()
    out: list[MediaCandidate] = []
    for c in candidates:
        if not c.url or c.url in seen_urls:
            continue
        if c.media_type == "image" and c.url in video_thumbs:
            continue
        seen_urls.add(c.url)
        c.carousel_index = len(out) + 1
        out.append(c)
    return out


# ---------------------------------------------------------------------------
# Threads-Specific Extraction Engine
# ---------------------------------------------------------------------------


def extract_threads_post_id(url: str) -> Optional[str]:
    m = re.search(r"/post/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


def classify_threads_page_error(text: str) -> tuple[bool, str]:
    """
    Inspect page text/HTML to distinguish authentication failures from
    unavailable/deleted content. Returns (auth_required, diagnostic_message).
    """
    low = (text or "").lower()
    if any(p in low for p in _UNAVAILABLE_PHRASES):
        return False, "This Threads post is unavailable or has been deleted."
    if any(p in low for p in _LOGIN_WALL_PHRASES):
        return True, (
            "This Threads post requires authentication or your session has expired. "
            "Open Settings → Media Accounts to sign in."
        )
    return False, ""


def _pick_best_image_candidate(image_versions2: Any) -> Optional[dict[str, Any]]:
    if not isinstance(image_versions2, dict):
        return None
    cands = image_versions2.get("candidates") or []
    valid = [c for c in cands if isinstance(c, dict) and c.get("url")]
    if not valid:
        return None
    return max(valid, key=lambda c: int(c.get("width") or 0) * int(c.get("height") or 0))


def _pick_best_video_version(video_versions: Any) -> Optional[dict[str, Any]]:
    if not isinstance(video_versions, list):
        return None
    valid = [v for v in video_versions if isinstance(v, dict) and v.get("url")]
    if not valid:
        return None
    return max(
        valid,
        key=lambda v: (
            int(v.get("width") or 0) * int(v.get("height") or 0),
            int(v.get("type") or 0),
        ),
    )


def _candidates_from_threads_post_dict(
    post: dict[str, Any],
    post_id: Optional[str] = None,
    method: str = "threads_embedded_json",
) -> tuple[list[MediaCandidate], str]:
    """Convert a Threads post JSON dict into ordered MediaCandidate objects + title."""
    user_obj = post.get("user") or {}
    username = str(user_obj.get("username") or "").strip()
    cap_obj = post.get("caption") or {}
    cap_text = str(cap_obj.get("text") or "").strip() if isinstance(cap_obj, dict) else ""
    cap_short = " ".join(cap_text.split()).strip()[:80].strip()

    if username and cap_short:
        title = f"{username} - {cap_short}"
    elif username:
        title = username
    elif cap_short:
        title = cap_short
    else:
        title = "Threads"

    resolved_post_id = str(post.get("code") or post_id or "") or None
    candidates: list[MediaCandidate] = []

    def _add_slide(node: dict[str, Any], idx: int) -> None:
        best_img = _pick_best_image_candidate(node.get("image_versions2"))
        thumb_url = clean_media_url(best_img["url"]) if best_img else None
        img_w = int(best_img.get("width") or 0) or None if best_img else None
        img_h = int(best_img.get("height") or 0) or None if best_img else None

        best_vid = _pick_best_video_version(node.get("video_versions"))
        if best_vid:
            vid_url = clean_media_url(best_vid["url"])
            if vid_url.startswith(("http://", "https://")):
                vw = int(best_vid.get("width") or node.get("original_width") or 0) or None
                vh = int(best_vid.get("height") or node.get("original_height") or 0) or None
                ext = infer_extension_from_url(vid_url) or ".mp4"
                candidates.append(
                    MediaCandidate(
                        media_id=make_media_id(vid_url, "video", idx),
                        media_type="video",
                        url=vid_url,
                        thumbnail_url=thumb_url,
                        mime_type=infer_mime_from_extension(ext) or "video/mp4",
                        extension=ext,
                        width=vw,
                        height=vh,
                        resolution=f"{vw}x{vh}" if vw and vh else None,
                        source_platform="Threads",
                        post_id=resolved_post_id,
                        carousel_index=idx,
                        extraction_method=method,
                    )
                )
                return

        if thumb_url and thumb_url.startswith(("http://", "https://")) and not is_avatar_or_ui_asset(thumb_url, img_w, img_h):
            w = img_w or (int(node.get("original_width") or 0) or None)
            h = img_h or (int(node.get("original_height") or 0) or None)
            ext = infer_extension_from_url(thumb_url) or ".jpg"
            candidates.append(
                MediaCandidate(
                    media_id=make_media_id(thumb_url, "image", idx),
                    media_type="image",
                    url=thumb_url,
                    thumbnail_url=thumb_url,
                    mime_type=infer_mime_from_extension(ext) or "image/jpeg",
                    extension=ext,
                    width=w,
                    height=h,
                    resolution=f"{w}x{h}" if w and h else None,
                    source_platform="Threads",
                    post_id=resolved_post_id,
                    carousel_index=idx,
                    extraction_method=method,
                )
            )

    carousel = post.get("carousel_media")
    if isinstance(carousel, list) and carousel:
        for i, slide in enumerate(carousel, start=1):
            if isinstance(slide, dict):
                _add_slide(slide, i)
    else:
        _add_slide(post, 1)

    return deduplicate_candidates(candidates), title


def _walk_for_threads_posts(obj: Any, out: list[dict[str, Any]]) -> None:
    """Recursively collect dicts that look like Threads post objects."""
    if isinstance(obj, dict):
        if "post" in obj and isinstance(obj["post"], dict):
            p = obj["post"]
            if p.get("code") or p.get("carousel_media") or p.get("video_versions") or p.get("image_versions2"):
                out.append(p)
        elif obj.get("code") and (
            obj.get("carousel_media") is not None
            or obj.get("video_versions") is not None
            or obj.get("image_versions2") is not None
        ):
            out.append(obj)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_for_threads_posts(v, out)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _walk_for_threads_posts(item, out)


def parse_threads_embedded_json(
    body_text: str,
    post_id: Optional[str] = None,
    method: str = "threads_embedded_json",
) -> tuple[list[MediaCandidate], str]:
    """
    Parse Threads media from either HTML <script type="application/json"> blocks
    or GraphQL JSON responses. Handles single images, single videos, image carousels,
    and mixed-media carousels while avoiding avatars and reply posts.
    """
    if not body_text:
        return [], ""

    posts: list[dict[str, Any]] = []

    # 1. If body_text is pure JSON (e.g., CDP GraphQL response)
    stripped = body_text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(body_text)
            _walk_for_threads_posts(parsed, posts)
        except Exception:
            pass

    # 2. Extract <script type="application/json" ...> blocks from HTML
    if not posts:
        for m in re.finditer(
            r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>',
            body_text,
            re.IGNORECASE | re.S,
        ):
            raw_json = m.group(1).strip()
            if not raw_json or (
                "carousel_media" not in raw_json
                and "video_versions" not in raw_json
                and "image_versions2" not in raw_json
            ):
                continue
            try:
                parsed = json.loads(raw_json)
                _walk_for_threads_posts(parsed, posts)
            except Exception:
                continue

    # 3. Prefer the post matching post_id if known
    if posts:
        if post_id:
            for p in posts:
                if str(p.get("code") or "") == post_id:
                    cands, title = _candidates_from_threads_post_dict(p, post_id=post_id, method=method)
                    if cands:
                        return cands, title
        # Otherwise pick the first post with actual media
        for p in posts:
            cands, title = _candidates_from_threads_post_dict(p, post_id=post_id, method=method)
            if cands:
                return cands, title

    return [], ""
