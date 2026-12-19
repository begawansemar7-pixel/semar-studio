"""Background task runner for the video pipeline:
script -> search terms -> voice -> subtitles -> footage -> video(s)."""
from __future__ import annotations

import json
import logging
import random
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app import config
from app.services import llm, material, subtitle, video, voice

log = logging.getLogger("semar.tasks")


class VideoParams(BaseModel):
    subject: str = Field("", max_length=500)
    script: str = Field("", max_length=20000)
    language: str = ""
    paragraphs: int = Field(1, ge=1, le=5)
    terms: list[str] = []
    source: Literal["pexels", "pixabay", "local"] = "pexels"
    local_materials: list[str] = []
    aspect: Literal["9:16", "16:9", "1:1"] = "9:16"
    concat_mode: Literal["random", "sequential"] = "random"
    clip_duration: int = Field(5, ge=2, le=15)
    video_count: int = Field(1, ge=1, le=5)
    voice: str = "id-ID-GadisNeural"
    voice_rate: float = Field(1.0, ge=0.5, le=2.0)
    voice_volume: float = Field(1.0, ge=0.1, le=2.0)
    bgm: str = "random"  # "" = none, "random", or a file name in resource/bgm
    bgm_volume: float = Field(0.2, ge=0.0, le=1.0)
    subtitles: bool = True
    font: str = ""
    font_size: int = Field(60, ge=20, le=140)
    color: str = "#FFFFFF"
    stroke_color: str = "#000000"
    stroke_width: float = Field(1.5, ge=0, le=6)
    position: Literal["bottom", "center", "top"] = "bottom"
    background: bool = False


class TaskManager:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers)
        self._lock = threading.Lock()
        self._tasks: dict[str, dict] = {}
        self._load()

    # ---------- state ----------
    def _load(self) -> None:
        for f in config.TASKS_DIR.glob("*/task.json"):
            try:
                task = json.loads(f.read_text("utf-8"))
            except json.JSONDecodeError:
                continue
            if task.get("status") in ("queued", "running"):
                task.update(status="failed", error="Interrupted: the server restarted.")
            self._tasks[task["id"]] = task

    def _save(self, task: dict) -> None:
        path = config.TASKS_DIR / task["id"] / "task.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(task, indent=2, ensure_ascii=False), "utf-8")

    def _update(self, task_id: str, **fields) -> None:
        with self._lock:
            task = self._tasks[task_id]
            task.update(fields)
            task["updated"] = time.time()
            self._save(task)

    def list(self) -> list[dict]:
        with self._lock:
            return sorted(self._tasks.values(), key=lambda t: t["created"], reverse=True)

    def get(self, task_id: str) -> dict | None:
        return self._tasks.get(task_id)

    def delete(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task["status"] in ("queued", "running"):
                return False
            self._tasks.pop(task_id)
        shutil.rmtree(config.TASKS_DIR / task_id, ignore_errors=True)
        return True

    def submit(self, params: VideoParams) -> str:
        task_id = uuid.uuid4().hex
        task = {
            "id": task_id,
            "status": "queued",
            "progress": 0,
            "step": "Waiting in queue",
            "error": "",
            "created": time.time(),
            "updated": time.time(),
            "params": params.model_dump(),
            "script": params.script,
            "terms": params.terms,
            "outputs": [],
        }
        with self._lock:
            self._tasks[task_id] = task
            self._save(task)
        self._pool.submit(self._run, task_id, params)
        return task_id

    # ---------- pipeline ----------
    def _run(self, task_id: str, p: VideoParams) -> None:
        work = config.TASKS_DIR / task_id
        step = lambda progress, text: self._update(task_id, progress=progress, step=text)  # noqa: E731
        try:
            self._update(task_id, status="running")
            video._ffmpeg()  # fail fast if ffmpeg is missing

            script = p.script.strip()
            if not script:
                if not p.subject.strip():
                    raise ValueError("Give a video subject or write a script.")
                step(5, "Writing the script")
                script = llm.generate_script(p.subject, p.language, p.paragraphs)
            self._update(task_id, script=script)

            terms = [t.strip() for t in p.terms if t.strip()]
            if p.source != "local" and not terms:
                step(10, "Choosing footage keywords")
                try:
                    terms = llm.generate_terms(p.subject or script[:200], script)
                except llm.LLMError:
                    terms = llm.fallback_terms(p.subject)
            self._update(task_id, terms=terms)

            step(15, "Recording the voice-over")
            voice_path = work / "voice.mp3"
            words = voice.synthesize(script, p.voice, p.voice_rate, p.voice_volume, voice_path)
            duration = video.probe_duration(voice_path)

            w, h = video.RESOLUTIONS[p.aspect]
            sub_playlist = None
            max_chars = 20 if p.aspect == "9:16" else 28 if p.aspect == "1:1" else 42
            lines = subtitle.lines_from_words(words, script, max_chars) or subtitle.lines_from_script(
                script, duration, max_chars
            )
            subtitle.write_srt(lines, work / "subtitles.srt")
            if p.subtitles:
                step(25, "Rendering subtitles")
                sub_playlist = subtitle.render(lines, work / "subs", w, h, p.model_dump())

            if p.source == "local":
                step(30, "Loading your materials")
                sources = material.local_materials(p.local_materials)
            else:
                step(30, f"Downloading footage from {p.source.capitalize()}")
                sources = material.download_videos(
                    terms, p.source, p.aspect, duration, p.clip_duration,
                    on_progress=lambda f: step(30 + int(25 * f), f"Downloading footage from {p.source.capitalize()}"),
                )

            step(55, "Preparing clips")
            clips_dir = work / "clips"
            clips_dir.mkdir(exist_ok=True)
            clips: list[tuple[Path, float]] = []
            for i, src in enumerate(sources):
                dst = clips_dir / f"clip_{i:03d}.mp4"
                try:
                    length = video.normalize_clip(src, dst, w, h, p.clip_duration, p.concat_mode == "random")
                    clips.append((dst, length))
                except video.VideoError as exc:
                    log.warning("skipping material %s: %s", src.name, exc)
                step(55 + int(15 * (i + 1) / len(sources)), "Preparing clips")
            if not clips:
                raise video.VideoError("None of the materials could be processed.")

            bgm = self._pick_bgm(p.bgm)
            outputs = []
            for n in range(p.video_count):
                label = f" {n + 1}/{p.video_count}" if p.video_count > 1 else ""
                step(70 + int(28 * n / p.video_count), f"Assembling video{label}")
                seq = video.build_sequence(clips, duration, shuffle=p.concat_mode == "random" or n > 0)
                raw = work / f"raw_{n + 1}.mp4"
                video.concat(seq, raw)
                final = work / f"final_{n + 1}.mp4"
                video.compose(raw, voice_path, duration, final, bgm, p.bgm_volume, sub_playlist)
                raw.unlink(missing_ok=True)
                thumb = work / f"thumb_{n + 1}.jpg"
                video.thumbnail(final, thumb)
                outputs.append({
                    "video": f"/files/{task_id}/{final.name}",
                    "thumb": f"/files/{task_id}/{thumb.name}" if thumb.exists() else "",
                })
                self._update(task_id, outputs=outputs)

            shutil.rmtree(clips_dir, ignore_errors=True)
            self._update(
                task_id, status="done", progress=100, step="Done", duration=round(duration, 1),
                srt=f"/files/{task_id}/subtitles.srt", audio=f"/files/{task_id}/voice.mp3",
            )
        except Exception as exc:  # report any failure on the task card
            log.exception("task %s failed", task_id)
            self._update(task_id, status="failed", error=str(exc))

    @staticmethod
    def _pick_bgm(choice: str) -> Path | None:
        if not choice:
            return None
        files = [f for f in config.BGM_DIR.iterdir() if f.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg")]
        if choice == "random":
            return random.choice(files) if files else None
        path = config.BGM_DIR / Path(choice).name
        return path if path.exists() else None
