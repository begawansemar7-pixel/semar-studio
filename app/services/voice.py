"""Text-to-speech with Microsoft Edge voices (free, no key) plus word timings."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

import edge_tts

_voices_cache: list[dict] | None = None


@dataclass
class Word:
    text: str
    start: float  # seconds
    end: float


async def _list_voices() -> list[dict]:
    voices = await edge_tts.list_voices()
    return [
        {
            "name": v["ShortName"],
            "gender": v.get("Gender", ""),
            "locale": v.get("Locale", ""),
        }
        for v in voices
    ]


def list_voices() -> list[dict]:
    global _voices_cache
    if _voices_cache is None:
        _voices_cache = sorted(asyncio.run(_list_voices()), key=lambda v: (v["locale"], v["name"]))
    return _voices_cache


def _pct(value: float) -> str:
    pct = int(round((value - 1.0) * 100))
    return f"{pct:+d}%"


async def _synthesize(text: str, voice: str, rate: float, volume: float, out: Path) -> list[Word]:
    comm = edge_tts.Communicate(text, voice, rate=_pct(rate), volume=_pct(volume), boundary="WordBoundary")
    words: list[Word] = []
    with out.open("wb") as fh:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 10_000_000
                words.append(Word(chunk["text"], start, start + chunk["duration"] / 10_000_000))
    return words


def synthesize(text: str, voice: str, rate: float, volume: float, out: Path) -> list[Word]:
    last_exc: Exception | None = None
    for _ in range(3):
        try:
            words = asyncio.run(_synthesize(text, voice, rate, volume, out))
            if out.exists() and out.stat().st_size > 0:
                return words
        except Exception as exc:  # network hiccups from the TTS service
            last_exc = exc
    raise RuntimeError(f"Text-to-speech failed for voice {voice}: {last_exc}")


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]
