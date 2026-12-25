"""Minimal Replicate client: run a model, wait for it, download the result."""
from __future__ import annotations

import base64
import io
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image

from app import config

API = "https://api.replicate.com/v1"


class ReplicateError(RuntimeError):
    pass


def _token(cfg: dict) -> str:
    token = cfg.get("replicate_api_token", "")
    if not token:
        raise ReplicateError("Add a Replicate API token in Settings → Story Factory.")
    return token


def _explain(resp: httpx.Response) -> str:
    try:
        detail = resp.json().get("detail") or resp.text
    except ValueError:
        detail = resp.text
    if resp.status_code == 401:
        return "The Replicate API token was rejected. Check it in Settings."
    if resp.status_code == 402:
        return "Replicate needs billing set up or more credit for this model."
    if resp.status_code == 404:
        return f"Replicate model not found. Check the model names in Settings. ({detail})"
    return f"Replicate error {resp.status_code}: {str(detail)[:300]}"


def image_data_uri(path: Path, max_side: int = 1024) -> str:
    """Small JPEG data URI, so a local image can be a model input without hosting it."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def run(model: str, inputs: dict, timeout: float = 1200) -> str:
    """Run `owner/name` (latest version) or `owner/name:version`; return the first output URL."""
    cfg = config.load()
    headers = {"authorization": f"Bearer {_token(cfg)}", "content-type": "application/json", "prefer": "wait=55"}
    proxy = cfg.get("proxy") or None
    with httpx.Client(timeout=90, proxy=proxy) as client:
        if ":" in model:
            resp = client.post(f"{API}/predictions", headers=headers, json={"version": model.split(":", 1)[1], "input": inputs})
        else:
            resp = client.post(f"{API}/models/{model}/predictions", headers=headers, json={"input": inputs})
        if resp.status_code >= 400:
            raise ReplicateError(_explain(resp))
        pred = resp.json()
        deadline = time.time() + timeout
        while pred.get("status") in ("starting", "processing"):
            if time.time() > deadline:
                raise ReplicateError(f"{model} took longer than {int(timeout / 60)} minutes.")
            time.sleep(4)
            resp = client.get(pred["urls"]["get"], headers={"authorization": headers["authorization"]})
            if resp.status_code >= 400:
                raise ReplicateError(_explain(resp))
            pred = resp.json()
    if pred.get("status") != "succeeded":
        raise ReplicateError(f"{model} failed: {str(pred.get('error') or pred.get('status'))[:300]}")
    out = pred.get("output")
    if isinstance(out, list):
        out = out[0] if out else None
    if isinstance(out, dict):
        out = out.get("url") or next(iter(out.values()), None)
    if not isinstance(out, str) or not out.startswith("http"):
        raise ReplicateError(f"{model} returned no file.")
    return out


def download(url: str, dest_stem: Path, default_ext: str) -> Path:
    ext = Path(urlparse(url).path).suffix.lower() or default_ext
    dest = dest_stem.with_suffix(ext)
    dest.parent.mkdir(parents=True, exist_ok=True)
    proxy = config.load().get("proxy") or None
    with httpx.Client(timeout=300, proxy=proxy, follow_redirects=True) as client, client.stream("GET", url) as resp:
        if resp.status_code >= 400:
            raise ReplicateError(f"Could not download the result ({resp.status_code}).")
        with dest.open("wb") as fh:
            for chunk in resp.iter_bytes(1 << 20):
                fh.write(chunk)
    return dest


# ---- model-specific inputs ----
def image_inputs(model: str, prompt: str, aspect: str, ref: Path | None = None) -> dict:
    m = model.lower()
    inputs: dict = {"prompt": prompt, "aspect_ratio": aspect}
    if "flux" in m:
        inputs["output_format"] = "jpg"
    if ref is not None:
        key = "input_image" if "kontext" in m else "image"
        inputs[key] = image_data_uri(ref)
    return inputs


def video_inputs(model: str, prompt: str, image: Path) -> dict:
    m = model.lower()
    if "minimax" in m or "hailuo" in m:
        key = "first_frame_image"
    elif "kling" in m:
        key = "start_image"
    else:  # wan, seedance and most image-to-video models
        key = "image"
    return {"prompt": prompt, key: image_data_uri(image, 1280)}
