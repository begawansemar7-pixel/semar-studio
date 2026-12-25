"""Claude turns a story into a production plan: cast, locations and shots."""
from __future__ import annotations

import json

import anthropic

from app import config


class StoryboardError(RuntimeError):
    pass


def _str(desc: str) -> dict:
    return {"type": "string", "description": desc}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = _obj({
    "title": _str("Short title in the story's language."),
    "logline": _str("One-sentence summary in the story's language."),
    "style_prompt": _str("English description of the visual style, used in every image prompt."),
    "characters": {"type": "array", "items": _obj({
        "id": _str("Short id such as c1, c2."),
        "name": _str("Name as used in the story."),
        "gender": {"type": "string", "enum": ["female", "male", "unknown"]},
        "description": _str("English visual description: age, build, face, hair, clothing. Fixed for the whole film."),
    })},
    "locations": {"type": "array", "items": _obj({
        "id": _str("Short id such as l1, l2."),
        "name": _str("Name of the place."),
        "description": _str("English visual description of the place, time of day and lighting."),
    })},
    "shots": {"type": "array", "items": _obj({
        "scene": {"type": "integer", "description": "Scene number, starting at 1."},
        "location_id": _str("Id of the location where the shot happens."),
        "character_ids": {"type": "array", "items": {"type": "string"}, "description": "Ids of characters visible in the frame."},
        "shot_type": _str("Framing in English, e.g. wide shot, medium shot, close-up."),
        "action": _str("English description of the single frame: who does what, expression, composition."),
        "motion": _str("English description of movement over about 5 seconds: subject motion and camera move."),
        "dialogue": _str("Spoken line in the story's language, or an empty string."),
        "speaker": _str("Id of the speaking character, 'narrator' for narration, or an empty string."),
    })},
})

SYSTEM = """You are the storyboard artist of an AI short-drama studio. You turn a story into a shot list
that an image model draws and a video model animates, one shot at a time.

How the plan is used:
- Each shot becomes one still image, then a clip of about 5 seconds. A shot shows one moment.
- The image prompt is built from the style, the shot's framing and action, the location description and the
  visible characters' descriptions. So character and location descriptions must be complete on their own
  and must not change between shots; write them once, in the characters and locations lists.
- Dialogue is read aloud by a text-to-speech voice over its shot. Keep each line to one or two short
  sentences; split longer speech across shots.

Write visual fields (style_prompt, descriptions, action, motion, shot_type) in English, since the image
and video models understand English best. Write title, logline and dialogue in the language requested.
Avoid text, signs and captions inside the frame, since image models draw them badly."""


def _client(cfg: dict) -> anthropic.Anthropic:
    key = cfg.get("anthropic_api_key") or (cfg.get("llm_api_key") if cfg.get("llm_provider") == "anthropic" else "")
    if not key:
        raise StoryboardError("Add an Anthropic API key in Settings → Story Factory.")
    proxy = cfg.get("proxy") or None
    http = anthropic.DefaultHttpxClient(proxy=proxy) if proxy else None
    return anthropic.Anthropic(api_key=key, http_client=http, timeout=600)


def generate(story: str, language: str, shots: int, style_hint: str, aspect: str) -> dict:
    cfg = config.load()
    client = _client(cfg)
    prompt = f"""Story:
<story>
{story}
</story>

Language for title, logline and dialogue: {language or "the same language as the story"}
Target number of shots: about {shots}
Frame: {aspect} ({"vertical" if aspect == "9:16" else "horizontal" if aspect == "16:9" else "square"})
Visual style wanted: {style_hint or "choose one that suits the story"}"""
    try:
        resp = client.beta.messages.create(
            model=cfg.get("factory_model") or "claude-opus-5-5",
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.AuthenticationError as exc:
        raise StoryboardError("The Anthropic API key was rejected. Check it in Settings.") from exc
    except anthropic.RateLimitError as exc:
        raise StoryboardError("Anthropic rate limit reached. Wait a minute and try again.") from exc
    except anthropic.APIStatusError as exc:
        raise StoryboardError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise StoryboardError("Could not reach the Anthropic API.") from exc

    if resp.stop_reason == "refusal":
        raise StoryboardError("Claude declined to storyboard this story.")
    if resp.stop_reason == "max_tokens":
        raise StoryboardError("The story is too long for one storyboard. Shorten it or ask for fewer shots.")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise StoryboardError("Claude returned an unreadable storyboard. Try again.") from exc
