"""Cut the film: one clip per shot (picture + dialogue), then join them and add
music and subtitles."""
from __future__ import annotations

from pathlib import Path

from app.services import video
from app.services.video import FPS, _cover, _run


def shot_clip(visual: Path, is_still: bool, audio: Path | None, duration: float, w: int, h: int, out: Path) -> None:
    """A clip of exactly `duration` seconds. Video shorter than that holds its last frame."""
    if is_still:
        moving = out.with_name(out.stem + "_still.mp4")
        video.normalize_clip(visual, moving, w, h, duration, False)
        visual = moving
    args = ["-i", str(visual)]
    args += ["-i", str(audio)] if audio else ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    args += [
        # Same pixel format and colour tags on every clip. Stills come in as full-range
        # bt470bg JPEG; a change of tags mid-film makes ffmpeg rebuild its filters,
        # which drops the subtitle overlay.
        "-vf", f"{_cover(w, h)},fps={FPS},tpad=stop_mode=clone:stop_duration={duration:.2f},"
               "scale=out_range=tv,format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-af", "aresample=48000,aformat=channel_layouts=stereo,apad",
        "-map", "0:v:0", "-map", "1:a:0", "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        str(out),
    ]
    _run(args)
    if is_still:
        visual.unlink(missing_ok=True)


def finish(joined: Path, out: Path, duration: float, bgm: Path | None, bgm_volume: float, subs: Path | None) -> None:
    args = ["-reinit_filter", "0", "-i", str(joined)]
    idx = 1
    bgm_idx = sub_idx = None
    if bgm:
        args += ["-stream_loop", "-1", "-i", str(bgm)]
        bgm_idx, idx = idx, idx + 1
    if subs:
        args += ["-f", "concat", "-safe", "0", "-i", str(subs)]
        sub_idx = idx
    graph = []
    if sub_idx is not None:
        graph.append(f"[{sub_idx}:v]format=rgba[subs]")
        graph.append("[0:v][subs]overlay=0:0:eof_action=pass:format=auto,format=yuv420p[v]")
    else:
        graph.append("[0:v]format=yuv420p[v]")
    if bgm_idx is not None:
        fade_at = max(duration - 2, 0)
        graph.append(f"[{bgm_idx}:a]volume={bgm_volume},afade=t=out:st={fade_at:.2f}:d=2[bg]")
        graph.append("[0:a][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        graph.append("[0:a]anull[a]")
    _run([
        *args, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{duration:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out),
    ])
