"""Paths and persisted settings (API keys, defaults)."""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORAGE = Path(os.environ.get("SEMAR_STORAGE", ROOT / "storage"))
TASKS_DIR = STORAGE / "tasks"
UPLOADS_DIR = STORAGE / "uploads"
CACHE_DIR = STORAGE / "cache_videos"
FACTORY_DIR = STORAGE / "factory"
BGM_DIR = ROOT / "resource" / "bgm"
FONTS_DIR = ROOT / "fonts"
WEB_DIR = ROOT / "web"
CONFIG_FILE = STORAGE / "config.json"

for d in (TASKS_DIR, UPLOADS_DIR, CACHE_DIR, FACTORY_DIR, BGM_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)

SECRET_KEYS = {"llm_api_key", "pexels_api_key", "pixabay_api_key", "anthropic_api_key", "replicate_api_token"}

DEFAULTS: dict = {
    "llm_provider": "openai",  # openai (any OpenAI-compatible API) | anthropic | none
    "llm_base_url": "https://api.openai.com/v1",
    "llm_model": "gpt-4o-mini",
    "llm_api_key": "",
    "pexels_api_key": "",
    "pixabay_api_key": "",
    "proxy": "",
    # Story Factory: Claude writes the storyboard, Replicate draws and animates it.
    "anthropic_api_key": "",
    "factory_model": "claude-opus-5-5",
    "replicate_api_token": "",
    "replicate_image_model": "black-forest-labs/flux-schnell",
    "replicate_ref_model": "black-forest-labs/flux-kontext-pro",
    "replicate_video_model": "wan-video/wan-2.2-i2v-fast",
}

_lock = threading.Lock()


def load() -> dict:
    data = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            data.update(json.loads(CONFIG_FILE.read_text("utf-8")))
        except json.JSONDecodeError:
            pass
    # Environment variables win, so keys can stay out of the file.
    for key in DEFAULTS:
        env = os.environ.get(f"SEMAR_{key.upper()}")
        if env:
            data[key] = env
    return data


def save(update: dict) -> dict:
    with _lock:
        current = load()
        for key, value in update.items():
            if key not in DEFAULTS or value is None:
                continue
            # A masked value coming back from the UI means "unchanged".
            if key in SECRET_KEYS and isinstance(value, str) and value.startswith("••"):
                continue
            current[key] = value
        CONFIG_FILE.write_text(json.dumps(current, indent=2), "utf-8")
        try:
            os.chmod(CONFIG_FILE, 0o600)
        except OSError:
            pass
        return current


def public_view(cfg: dict) -> dict:
    out = {}
    for key, value in cfg.items():
        if key in SECRET_KEYS:
            out[key] = ("••••" + value[-4:]) if value else ""
        else:
            out[key] = value
    return out


def ffmpeg_bin(name: str = "ffmpeg") -> str | None:
    env = os.environ.get("FFMPEG_PATH" if name == "ffmpeg" else "FFPROBE_PATH")
    if env and Path(env).exists():
        return env
    local = ROOT / "bin" / name
    if local.exists():
        return str(local)
    return shutil.which(name)
