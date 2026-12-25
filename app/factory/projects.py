"""Story Factory projects: storage, edits and the production jobs
(storyboard -> cast & location art -> shot images -> shot videos -> film)."""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app import config
from app.factory import assemble, replicate, storyboard
from app.services import subtitle, video, voice

log = logging.getLogger("semar.factory")

Aspect = Literal["9:16", "16:9", "1:1"]
JobKind = Literal["storyboard", "assets", "images", "videos", "film", "all"]
PARALLEL = 3  # Replicate predictions running at once within one job


# ---------------- request models ----------------
class NewProject(BaseModel):
    title: str = Field("", max_length=120)
    story: str = Field("", max_length=30000)
    style: str = Field("", max_length=500)
    language: str = Field("Indonesian", max_length=40)
    locale: str = Field("id", max_length=10)
    aspect: Aspect = "9:16"
    shots_target: int = Field(12, ge=3, le=40)


class CharacterIn(BaseModel):
    id: str = Field("", max_length=40)
    name: str = Field("", max_length=80)
    gender: Literal["female", "male", "unknown"] = "unknown"
    description: str = Field("", max_length=2000)
    voice: str = Field("", max_length=80)


class LocationIn(BaseModel):
    id: str = Field("", max_length=40)
    name: str = Field("", max_length=80)
    description: str = Field("", max_length=2000)


class ShotIn(BaseModel):
    id: str = Field("", max_length=40)
    scene: int = Field(1, ge=1, le=999)
    location_id: str = Field("", max_length=40)
    character_ids: list[str] = []
    shot_type: str = Field("", max_length=120)
    action: str = Field("", max_length=2000)
    motion: str = Field("", max_length=1000)
    dialogue: str = Field("", max_length=1000)
    speaker: str = Field("", max_length=40)
    duration: float = Field(5, ge=1, le=20)


class ProjectEdit(BaseModel):
    title: str | None = Field(None, max_length=120)
    story: str | None = Field(None, max_length=30000)
    style: str | None = Field(None, max_length=500)
    style_prompt: str | None = Field(None, max_length=2000)
    language: str | None = Field(None, max_length=40)
    locale: str | None = Field(None, max_length=10)
    aspect: Aspect | None = None
    shots_target: int | None = Field(None, ge=3, le=40)
    narrator_voice: str | None = Field(None, max_length=80)
    bgm: str | None = Field(None, max_length=200)
    bgm_volume: float | None = Field(None, ge=0, le=1)
    subtitles: bool | None = None
    characters: list[CharacterIn] | None = Field(None, max_length=30)
    locations: list[LocationIn] | None = Field(None, max_length=30)
    shots: list[ShotIn] | None = Field(None, max_length=80)


class JobRequest(BaseModel):
    kind: JobKind
    ids: list[str] = []  # limit to these characters/locations/shots; they are redone even if done
    force: bool = False  # redo everything of this kind


class Busy(RuntimeError):
    pass


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:8]


# ---------------- voices ----------------
def _default_voices(locale: str) -> dict[str, list[str]]:
    try:
        voices = [v for v in voice.list_voices() if v["locale"].split("-")[0] == locale]
    except Exception:  # no network: fall back to known Indonesian voices
        voices = []
    out = {
        "female": [v["name"] for v in voices if v["gender"].lower() == "female"],
        "male": [v["name"] for v in voices if v["gender"].lower() == "male"],
    }
    if not out["female"] and not out["male"]:
        out = {"female": ["id-ID-GadisNeural"], "male": ["id-ID-ArdiNeural"]}
    return out


def _assign_voices(project: dict) -> None:
    pool = _default_voices(project.get("locale", "id"))
    everyone = pool["female"] + pool["male"]
    used = {"female": 0, "male": 0}
    if not project.get("narrator_voice"):
        project["narrator_voice"] = (pool["female"] or everyone)[0]
    for c in project["characters"]:
        if c.get("voice"):
            continue
        g = c.get("gender") if c.get("gender") in ("female", "male") and pool[c.get("gender")] else None
        if g:
            c["voice"] = pool[g][used[g] % len(pool[g])]
            used[g] += 1
        else:
            c["voice"] = everyone[(used["female"] + used["male"]) % len(everyone)]
            used["female"] += 1


# ---------------- manager ----------------
class ProjectManager:
    def __init__(self, workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=workers)
        self._lock = threading.RLock()
        self._projects: dict[str, dict] = {}
        for f in config.FACTORY_DIR.glob("*/project.json"):
            try:
                p = json.loads(f.read_text("utf-8"))
            except json.JSONDecodeError:
                continue
            if p.get("job") and p["job"].get("status") == "running":
                p["job"].update(status="failed", error="Interrupted: the server restarted.")
            self._projects[p["id"]] = p

    # ---- storage ----
    def dir(self, pid: str) -> Path:
        return config.FACTORY_DIR / pid

    def _save(self, p: dict) -> None:
        p["updated"] = time.time()
        path = self.dir(p["id"]) / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, indent=2, ensure_ascii=False), "utf-8")
        tmp.replace(path)

    def list(self) -> list[dict]:
        with self._lock:
            return sorted(self._projects.values(), key=lambda p: p["updated"], reverse=True)

    def get(self, pid: str) -> dict | None:
        with self._lock:
            p = self._projects.get(pid)
            return json.loads(json.dumps(p)) if p else None

    def create(self, req: NewProject) -> dict:
        now = time.time()
        p = {
            "id": uuid.uuid4().hex, "created": now, "updated": now,
            "title": req.title.strip() or "Untitled story", "logline": "",
            "story": req.story, "style": req.style, "style_prompt": "",
            "language": req.language, "locale": req.locale, "aspect": req.aspect, "shots_target": req.shots_target,
            "narrator_voice": "", "bgm": "random", "bgm_volume": 0.15, "subtitles": True,
            "characters": [], "locations": [], "shots": [], "film": None, "job": None,
        }
        with self._lock:
            self._projects[p["id"]] = p
            self._save(p)
        return self.get(p["id"])

    def delete(self, pid: str) -> bool:
        with self._lock:
            p = self._projects.get(pid)
            if not p or self._running(p):
                return False
            self._projects.pop(pid)
        shutil.rmtree(self.dir(pid), ignore_errors=True)
        return True

    @staticmethod
    def _running(p: dict) -> bool:
        return bool(p.get("job") and p["job"].get("status") == "running")

    def edit(self, pid: str, req: ProjectEdit) -> dict:
        with self._lock:
            p = self._projects[pid]
            if self._running(p):
                raise Busy("Wait for the current job to finish before editing.")
            data = req.model_dump(exclude_none=True)
            for key in ("characters", "locations", "shots"):
                if key in data:
                    p[key] = self._merge(p[key], data.pop(key), {"characters": "c", "locations": "l", "shots": "s"}[key])
            p.update(data)
            self._save(p)
        return self.get(pid)

    @staticmethod
    def _merge(old: list[dict], new: list[dict], prefix: str) -> list[dict]:
        """Take the edited text from the client; keep generated media from the server."""
        by_id = {o["id"]: o for o in old}
        out = []
        for item in new:
            prev = by_id.get(item.get("id") or "")
            if not prev:
                item["id"] = _new_id(prefix)
            for media in ("image", "video", "error"):
                item[media] = prev.get(media, "") if prev else ""
            out.append(item)
        return out

    # ---- jobs ----
    def start(self, pid: str, req: JobRequest) -> dict:
        with self._lock:
            p = self._projects[pid]
            if self._running(p):
                raise Busy("A job is already running for this project.")
            if req.kind == "storyboard" and not p["story"].strip():
                raise ValueError("Write or paste a story first.")
            if req.kind != "storyboard" and not p["shots"]:
                raise ValueError("Create the storyboard first.")
            p["job"] = {"kind": req.kind, "status": "running", "progress": 0, "step": "Starting", "error": "", "started": time.time()}
            self._save(p)
        self._pool.submit(self._run, pid, req)
        return self.get(pid)

    def _step(self, pid: str, progress: int, step: str) -> None:
        with self._lock:
            p = self._projects[pid]
            p["job"].update(progress=max(0, min(100, progress)), step=step)
            self._save(p)

    def _set(self, pid: str, item: dict, **fields) -> None:
        with self._lock:
            item.update(fields)
            self._save(self._projects[pid])

    def _run(self, pid: str, req: JobRequest) -> None:
        p = self._projects[pid]
        failures: list[str] = []
        try:
            kinds = ["assets", "images", "videos", "film"] if req.kind == "all" else [req.kind]
            span = 100 / len(kinds)
            for n, kind in enumerate(kinds):
                lo = int(n * span)
                report = lambda f, text, lo=lo: self._step(pid, lo + int(f * span), text)  # noqa: E731
                if kind == "storyboard":
                    self._storyboard(pid, report)
                elif kind == "assets":
                    failures += self._assets(pid, req, report)
                elif kind == "images":
                    failures += self._shot_media(pid, req, "image", report)
                elif kind == "videos":
                    failures += self._shot_media(pid, req, "video", report)
                elif kind == "film":
                    self._film(pid, report)
            with self._lock:
                note = ""
                if failures:
                    note = f"{len(failures)} item(s) failed: " + "; ".join(failures[:3])
                p["job"].update(status="done", progress=100, step="Done", error=note)
                self._save(p)
        except Exception as exc:
            log.exception("factory job %s/%s failed", pid, req.kind)
            with self._lock:
                p["job"].update(status="failed", error=str(exc))
                self._save(p)

    # ---- storyboard ----
    def _storyboard(self, pid: str, report) -> None:
        p = self._projects[pid]
        report(0.1, "Claude is writing the storyboard")
        plan = storyboard.generate(p["story"], p["language"], p["shots_target"], p["style"], p["aspect"])
        chars = [{**c, "voice": "", "image": "", "error": ""} for c in plan.get("characters", [])]
        locs = [{**loc, "image": "", "error": ""} for loc in plan.get("locations", [])]
        shots = []
        for s in plan.get("shots", []):
            shots.append({
                "id": _new_id("s"), "scene": int(s.get("scene") or 1), "location_id": s.get("location_id", ""),
                "character_ids": list(s.get("character_ids") or []), "shot_type": s.get("shot_type", ""),
                "action": s.get("action", ""), "motion": s.get("motion", ""), "dialogue": s.get("dialogue", ""),
                "speaker": s.get("speaker", ""), "duration": 5, "image": "", "video": "", "error": "",
            })
        if not shots:
            raise storyboard.StoryboardError("Claude returned no shots. Try again or add more detail to the story.")
        report(0.9, "Choosing voices")
        with self._lock:
            p.update(
                title=plan.get("title") or p["title"], logline=plan.get("logline", ""),
                style_prompt=plan.get("style_prompt", ""), characters=chars, locations=locs, shots=shots, film=None,
            )
            p["narrator_voice"] = ""
            _assign_voices(p)
            self._save(p)

    # ---- prompts ----
    @staticmethod
    def _style(p: dict) -> str:
        return p.get("style_prompt") or p.get("style") or "cinematic, detailed"

    def _shot_prompt(self, p: dict, shot: dict, ref_name: str = "") -> str:
        chars = {c["id"]: c for c in p["characters"]}
        loc = next((x for x in p["locations"] if x["id"] == shot.get("location_id")), None)
        parts = [self._style(p), f"{shot.get('shot_type', '')}: {shot.get('action', '')}"]
        if loc:
            parts.append(f"Setting: {loc['description']}")
        cast = [chars[c] for c in shot.get("character_ids", []) if c in chars]
        for c in cast:
            if c["name"] == ref_name:
                parts.append(f"{c['name']} is the person in the reference image; keep their face, hair and clothing.")
            else:
                parts.append(f"{c['name']}: {c['description']}")
        parts.append("No text, no captions, no watermark.")
        return ". ".join(x.strip(". ") for x in parts if x.strip())

    # ---- media helpers ----
    def _media_path(self, pid: str, stem: str) -> Path:
        return self.dir(pid) / "media" / f"{stem}_{int(time.time() * 1000)}"

    def _replace_media(self, pid: str, item: dict, key: str, new: Path) -> None:
        old = item.get(key)
        self._set(pid, item, **{key: new.relative_to(self.dir(pid)).as_posix(), "error": ""})
        if old:
            (self.dir(pid) / old).unlink(missing_ok=True)

    def _todo(self, items: list[dict], key: str, req: JobRequest) -> list[dict]:
        if req.ids:
            return [i for i in items if i["id"] in req.ids]
        return [i for i in items if req.force or not i.get(key)]

    def _parallel(self, pid: str, items: list[dict], work, label: str, report, name=None) -> list[str]:
        failures: list[str] = []
        done = 0
        if not items:
            return failures

        def one(item: dict) -> None:
            try:
                work(item)
            except Exception as exc:  # keep going with the other items
                log.warning("factory %s %s failed: %s", label, item.get("id"), exc)
                self._set(pid, item, error=str(exc))
                failures.append(f"{name(item) if name else item.get('name') or item['id']}: {exc}")

        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            for _ in pool.map(one, items):
                done += 1
                report(done / len(items), f"{label} {done}/{len(items)}")
        return failures

    # ---- cast & locations ----
    def _assets(self, pid: str, req: JobRequest, report) -> list[str]:
        p = self._projects[pid]
        model = config.load().get("replicate_image_model") or "black-forest-labs/flux-schnell"
        items = self._todo(p["characters"], "image", req) + self._todo(p["locations"], "image", req)
        report(0, "Drawing cast and locations")

        def work(item: dict) -> None:
            if item["id"] in {c["id"] for c in p["characters"]}:
                prompt = (f"{self._style(p)}. Character design sheet of {item['name']}: {item['description']}. "
                          "Full body, front view, neutral pose, plain light background. No text.")
                aspect = "3:4"
            else:
                prompt = f"{self._style(p)}. Establishing shot, no people: {item['description']}. No text."
                aspect = p["aspect"]
            url = replicate.run(model, replicate.image_inputs(model, prompt, aspect))
            self._replace_media(pid, item, "image", replicate.download(url, self._media_path(pid, item["id"]), ".jpg"))

        return self._parallel(pid, items, work, "Drawing cast and locations", report)

    # ---- shots ----
    def _shot_media(self, pid: str, req: JobRequest, key: str, report) -> list[str]:
        p = self._projects[pid]
        cfg = config.load()
        items = self._todo(p["shots"], key, req)
        number = {s["id"]: i + 1 for i, s in enumerate(p["shots"])}

        def image(shot: dict) -> None:
            model = cfg.get("replicate_image_model") or "black-forest-labs/flux-schnell"
            ref_model = cfg.get("replicate_ref_model", "")
            chars = {c["id"]: c for c in p["characters"]}
            ref = next((chars[c] for c in shot.get("character_ids", []) if c in chars and chars[c].get("image")), None)
            if ref and ref_model:
                prompt = self._shot_prompt(p, shot, ref["name"])
                inputs = replicate.image_inputs(ref_model, prompt, p["aspect"], self.dir(pid) / ref["image"])
                url = replicate.run(ref_model, inputs)
            else:
                url = replicate.run(model, replicate.image_inputs(model, self._shot_prompt(p, shot), p["aspect"]))
            self._replace_media(pid, shot, "image", replicate.download(url, self._media_path(pid, shot["id"]), ".jpg"))

        def clip(shot: dict) -> None:
            if not shot.get("image"):
                raise RuntimeError("needs a picture first")
            model = cfg.get("replicate_video_model") or "wan-video/wan-2.2-i2v-fast"
            prompt = ". ".join(x for x in (shot.get("motion", ""), shot.get("action", ""), self._style(p)) if x)
            url = replicate.run(model, replicate.video_inputs(model, prompt, self.dir(pid) / shot["image"]))
            self._replace_media(pid, shot, "video", replicate.download(url, self._media_path(pid, shot["id"] + "_v"), ".mp4"))

        if key == "video":
            items = [s for s in items if s.get("image")] if not req.ids else items
        label = "Drawing shots" if key == "image" else "Animating shots"
        report(0, label)
        return self._parallel(pid, items, image if key == "image" else clip, label, report,
                              name=lambda s: f"shot {number.get(s['id'], '?')}")

    # ---- film ----
    def _film(self, pid: str, report) -> None:
        from app.tasks import TaskManager  # reuse the music picker

        p = self._projects[pid]
        video._ffmpeg()
        missing = [str(i + 1) for i, s in enumerate(p["shots"]) if not (s.get("video") or s.get("image"))]
        if missing:
            raise RuntimeError(f"Shots without a picture: {', '.join(missing)}. Draw them first.")
        w, h = video.RESOLUTIONS[p["aspect"]]
        work = self.dir(pid) / "cut"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        chars = {c["id"]: c for c in p["characters"]}
        max_chars = 20 if p["aspect"] == "9:16" else 28 if p["aspect"] == "1:1" else 42
        clips: list[Path] = []
        lines: list[subtitle.Line] = []
        offset = 0.0
        total = len(p["shots"])
        for i, shot in enumerate(p["shots"]):
            report(0.85 * i / total, f"Cutting shot {i + 1}/{total}")
            audio = None
            words: list = []
            spoken = shot.get("dialogue", "").strip()
            if spoken:
                speaker = chars.get(shot.get("speaker", ""))
                v = (speaker or {}).get("voice") or p.get("narrator_voice") or "id-ID-GadisNeural"
                audio = work / f"line_{i:03d}.mp3"
                words = voice.synthesize(spoken, v, 1.0, 1.0, audio)
            src = self.dir(pid) / (shot.get("video") or shot["image"])
            base = video.probe_duration(src) if shot.get("video") else float(shot.get("duration") or 5)
            alen = video.probe_duration(audio) if audio else 0.0
            dur = max(base, alen + 0.5 if audio else 0, 1.5)
            clip = work / f"shot_{i:03d}.mp4"
            assemble.shot_clip(src, not shot.get("video"), audio, dur, w, h, clip)
            clips.append(clip)
            if spoken:
                shot_lines = subtitle.lines_from_words(words, spoken, max_chars) or subtitle.lines_from_script(spoken, alen, max_chars)
                lines += [subtitle.Line(ln.text, ln.start + offset, ln.end + offset) for ln in shot_lines]
            offset += dur

        report(0.88, "Joining shots")
        joined = work / "joined.mp4"
        video.concat(clips, joined)
        subs = None
        if p.get("subtitles", True) and lines:
            report(0.9, "Rendering subtitles")
            subs = subtitle.render(lines, work / "subs", w, h, {"font_size": 56, "position": "bottom", "stroke_width": 2})
            subtitle.write_srt(lines, work / "film.srt")
        report(0.93, "Adding music")
        final = self._media_path(pid, "film").with_suffix(".mp4")
        final.parent.mkdir(parents=True, exist_ok=True)
        assemble.finish(joined, final, offset, TaskManager._pick_bgm(p.get("bgm", "")), float(p.get("bgm_volume", 0.15)), subs)
        thumb = final.with_suffix(".jpg")
        video.thumbnail(final, thumb)
        srt = None
        if (work / "film.srt").exists():
            srt = final.with_suffix(".srt")
            shutil.copy(work / "film.srt", srt)
        old = p.get("film") or {}
        rel = lambda f: f.relative_to(self.dir(pid)).as_posix() if f and f.exists() else ""  # noqa: E731
        with self._lock:
            p["film"] = {"video": rel(final), "thumb": rel(thumb), "srt": rel(srt), "duration": round(offset, 1)}
            self._save(p)
        for key in ("video", "thumb", "srt"):
            if old.get(key):
                (self.dir(pid) / old[key]).unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
