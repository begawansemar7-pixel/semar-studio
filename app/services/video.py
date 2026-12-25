"""Video assembly with ffmpeg: normalize clips, loop them to the voice-over
length, then add voice, background music and subtitles."""
from __future__ import annotations

import random
import re
import subprocess
from pathlib import Path

from app import config
from app.services.material import is_image

FPS = 30
RESOLUTIONS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}


class VideoError(RuntimeError):
    pass


def _ffmpeg() -> str:
    exe = config.ffmpeg_bin("ffmpeg")
    if not exe:
        raise VideoError("ffmpeg was not found. Install ffmpeg or set FFMPEG_PATH.")
    return exe


def _run(args: list[str]) -> None:
    proc = subprocess.run([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise VideoError(f"ffmpeg failed: {proc.stderr.strip()[-600:]}")


def probe_duration(path: Path) -> float:
    probe = config.ffmpeg_bin("ffprobe")
    if probe:
        out = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True,
            text=True,
        ).stdout.strip()
        try:
            return float(out)
        except ValueError:
            pass
    # No ffprobe: read the duration ffmpeg prints for an input.
    err = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", err)
    if not m:
        raise VideoError(f"Could not read duration of {path.name}")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def _cover(w: int, h: int) -> str:
    return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"


def normalize_clip(src: Path, dst: Path, w: int, h: int, max_len: float, random_start: bool) -> float:
    """Re-encode one material to a uniform clip. Returns its length in seconds."""
    if is_image(src):
        frames = int(max_len * FPS)
        zoom = f"zoompan=z='1+0.12*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={FPS}"
        vf = f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},{zoom},setsar=1,format=yuv420p"
        _run(["-i", str(src), "-vf", vf, "-frames:v", str(frames), "-an",
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(dst)])
        return max_len
    length = probe_duration(src)
    take = min(max_len, length)
    start = random.uniform(0, length - take) if random_start and length > take + 0.5 else 0.0
    vf = f"{_cover(w, h)},fps={FPS},format=yuv420p"
    _run(["-ss", f"{start:.2f}", "-t", f"{take:.2f}", "-i", str(src), "-vf", vf, "-an",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(dst)])
    return take


def build_sequence(clips: list[tuple[Path, float]], target: float, shuffle: bool) -> list[Path]:
    """Order clips (repeating them if needed) until they cover `target` seconds."""
    order = clips[:]
    if shuffle:
        random.shuffle(order)
    seq: list[Path] = []
    total = 0.0
    while total < target and order:
        for path, length in order:
            seq.append(path)
            total += length
            if total >= target:
                break
    return seq


def concat(paths: list[Path], out: Path) -> None:
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in paths), "utf-8")
    _run(["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(out)])


def compose(
    raw_video: Path,
    voice: Path,
    duration: float,
    out: Path,
    bgm: Path | None = None,
    bgm_volume: float = 0.2,
    subtitles: Path | None = None,
) -> None:
    # Clips made from images and from videos can carry different colour tags; without
    # -reinit_filter 0, ffmpeg rebuilds the filters at the change and loses the subtitles.
    args = ["-reinit_filter", "0", "-i", str(raw_video), "-i", str(voice)]
    idx = 2
    bgm_idx = sub_idx = None
    if bgm:
        args += ["-stream_loop", "-1", "-i", str(bgm)]
        bgm_idx, idx = idx, idx + 1
    if subtitles:
        args += ["-f", "concat", "-safe", "0", "-i", str(subtitles)]
        sub_idx, idx = idx, idx + 1

    graph = []
    if sub_idx is not None:
        graph.append(f"[{sub_idx}:v]format=rgba[subs]")
        graph.append("[0:v][subs]overlay=0:0:eof_action=pass:format=auto,format=yuv420p[v]")
    else:
        graph.append("[0:v]format=yuv420p[v]")
    if bgm_idx is not None:
        fade_at = max(duration - 2, 0)
        graph.append(f"[{bgm_idx}:a]volume={bgm_volume},afade=t=out:st={fade_at:.2f}:d=2[bg]")
        graph.append("[1:a][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        graph.append("[1:a]anull[a]")

    args += [
        "-filter_complex", ";".join(graph),
        "-map", "[v]", "-map", "[a]",
        "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(out),
    ]
    _run(args)


def thumbnail(video: Path, out: Path) -> None:
    try:
        _run(["-ss", "1", "-i", str(video), "-frames:v", "1", "-vf", "scale=360:-2", str(out)])
    except VideoError:
        pass
