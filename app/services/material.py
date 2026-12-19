"""Stock footage search and download (Pexels, Pixabay) and local materials."""
from __future__ import annotations

import hashlib
import logging
import random
from pathlib import Path

import httpx

from app import config

log = logging.getLogger("semar.material")

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


class MaterialError(RuntimeError):
    pass


def _orientation(aspect: str) -> str:
    return {"9:16": "portrait", "16:9": "landscape", "1:1": "square"}.get(aspect, "portrait")


def search_pexels(term: str, aspect: str, min_duration: float, client: httpx.Client, key: str) -> list[dict]:
    resp = client.get(
        "https://api.pexels.com/videos/search",
        params={"query": term, "per_page": 20, "orientation": _orientation(aspect)},
        headers={"Authorization": key},
    )
    if resp.status_code >= 400:
        raise MaterialError(f"Pexels error {resp.status_code}: {resp.text[:200]}")
    items = []
    for video in resp.json().get("videos", []):
        if video.get("duration", 0) < min_duration:
            continue
        files = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")]
        if not files:
            continue
        # Prefer ~1080p: the smallest file at least 1080 wide/high, else the largest.
        files.sort(key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))
        good = [f for f in files if min(f.get("width") or 0, f.get("height") or 0) >= 1080]
        best = good[0] if good else files[-1]
        items.append({"url": best["link"], "duration": video.get("duration", 0), "source": "pexels"})
    return items


def search_pixabay(term: str, aspect: str, min_duration: float, client: httpx.Client, key: str) -> list[dict]:
    resp = client.get(
        "https://pixabay.com/api/videos/",
        params={"q": term, "key": key, "per_page": 50, "video_type": "film", "safesearch": "true"},
    )
    if resp.status_code >= 400:
        raise MaterialError(f"Pixabay error {resp.status_code}: {resp.text[:200]}")
    items = []
    for hit in resp.json().get("hits", []):
        if hit.get("duration", 0) < min_duration:
            continue
        videos = hit.get("videos", {})
        best = videos.get("large") or videos.get("medium") or {}
        if not best.get("url"):
            continue
        items.append({"url": best["url"], "duration": hit.get("duration", 0), "source": "pixabay"})
    return items


def _download(url: str, client: httpx.Client) -> Path | None:
    name = hashlib.md5(url.encode()).hexdigest() + ".mp4"
    target = config.CACHE_DIR / name
    if target.exists() and target.stat().st_size > 0:
        return target
    tmp = target.with_suffix(".part")
    try:
        with client.stream("GET", url, follow_redirects=True) as resp:
            if resp.status_code >= 400:
                return None
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes(1 << 16):
                    fh.write(chunk)
        tmp.rename(target)
        return target
    except httpx.HTTPError as exc:
        log.warning("download failed %s: %s", url, exc)
        tmp.unlink(missing_ok=True)
        return None


def download_videos(
    terms: list[str],
    source: str,
    aspect: str,
    audio_duration: float,
    clip_duration: float,
    on_progress=None,
) -> list[Path]:
    cfg = config.load()
    key = cfg.get(f"{source}_api_key", "")
    if not key:
        raise MaterialError(f"{source.capitalize()} API key is missing. Add it in Settings.")
    search = search_pexels if source == "pexels" else search_pixabay

    with httpx.Client(timeout=60, proxy=cfg.get("proxy") or None) as client:
        found: list[dict] = []
        seen: set[str] = set()
        for term in terms:
            try:
                for item in search(term, aspect, clip_duration, client, key):
                    if item["url"] not in seen:
                        seen.add(item["url"])
                        found.append(item)
            except (MaterialError, httpx.HTTPError) as exc:
                log.warning("search '%s' failed: %s", term, exc)
        if not found:
            raise MaterialError("No stock videos found for these keywords. Try other keywords.")

        random.shuffle(found)
        paths: list[Path] = []
        total = 0.0
        for item in found:
            path = _download(item["url"], client)
            if path:
                paths.append(path)
                total += min(clip_duration, item["duration"])
                if on_progress:
                    on_progress(min(total / max(audio_duration, 1), 1.0))
            # Enough distinct footage to cover the voice-over.
            if total >= audio_duration:
                break
        if not paths:
            raise MaterialError("Could not download any stock video.")
        return paths


def local_materials(names: list[str]) -> list[Path]:
    paths = []
    for name in names:
        path = (config.UPLOADS_DIR / Path(name).name).resolve()
        if path.parent == config.UPLOADS_DIR.resolve() and path.exists():
            paths.append(path)
    if not paths:
        raise MaterialError("No local materials selected. Upload videos or images first.")
    return paths


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXT
