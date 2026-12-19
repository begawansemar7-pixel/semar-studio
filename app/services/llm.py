"""Script and search-term generation with an LLM.

Supports any OpenAI-compatible Chat Completions API (OpenAI, DeepSeek, Groq,
Moonshot, Ollama, Gemini's OpenAI endpoint, ...) and the Anthropic Messages API.
"""
from __future__ import annotations

import json
import re

import httpx

from app import config


class LLMError(RuntimeError):
    pass


def _chat(prompt: str, cfg: dict) -> str:
    provider = cfg.get("llm_provider", "openai")
    key = cfg.get("llm_api_key", "")
    model = cfg.get("llm_model", "")
    proxy = cfg.get("proxy") or None
    if provider == "none":
        raise LLMError("No LLM provider configured. Open Settings, or write the script yourself.")

    with httpx.Client(timeout=120, proxy=proxy) as client:
        if provider == "anthropic":
            if not key:
                raise LLMError("Anthropic API key is missing (Settings).")
            resp = client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model or "claude-sonnet-5-5",
                    "max_tokens": 2048,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            if resp.status_code >= 400:
                raise LLMError(f"Anthropic API error {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")

        base = (cfg.get("llm_base_url") or "https://api.openai.com/v1").rstrip("/")
        headers = {"content-type": "application/json"}
        if key:
            headers["authorization"] = f"Bearer {key}"
        resp = client.post(
            f"{base}/chat/completions",
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": prompt}]},
        )
        if resp.status_code >= 400:
            raise LLMError(f"LLM API error {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"Unexpected LLM response: {resp.text[:300]}") from exc


def _clean_script(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = text.replace("*", "").replace("#", "")
    text = re.sub(r"\[.*?\]", "", text)
    text = re.sub(r"\(.*?\)", "", text)
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n\n".join(ln for ln in lines if ln)


def generate_script(subject: str, language: str = "", paragraphs: int = 1) -> str:
    lang_rule = f"- Write the script in {language}.\n" if language else "- Write in the same language as the subject.\n"
    prompt = f"""# Role: Video Script Writer

Write the voice-over script for a short vertical video about this subject:
"{subject}"

Rules:
- Return only the spoken script, as {paragraphs} paragraph(s), with no title.
- No markdown, no headings, no stage directions, no "voice-over:" labels.
- Do not mention this prompt, the word "script", or the number of paragraphs.
- Open with a hook in the first sentence; keep sentences short and concrete.
{lang_rule}"""
    script = _clean_script(_chat(prompt, config.load()))
    if not script:
        raise LLMError("The LLM returned an empty script.")
    return script


def generate_terms(subject: str, script: str, amount: int = 5) -> list[str]:
    prompt = f"""# Role: Stock Footage Researcher

Give {amount} search terms for finding stock video footage for this video.

Subject: {subject}
Script: {script[:2000]}

Rules:
- Return ONLY a JSON array of strings, e.g. ["city at night", "coffee beans"].
- Every term is in English, 1-3 words, and describes something visible on screen.
- Each term must relate to the subject.
"""
    raw = _chat(prompt, config.load())
    match = re.search(r"\[.*\]", raw, flags=re.S)
    terms: list[str] = []
    if match:
        try:
            terms = [str(t).strip() for t in json.loads(match.group(0)) if str(t).strip()]
        except json.JSONDecodeError:
            pass
    if not terms:
        terms = [t.strip(" \"'") for t in re.split(r"[,\n]", raw) if t.strip(" \"'")]
    return terms[:amount]


def fallback_terms(subject: str) -> list[str]:
    """Used when no LLM is configured: the subject itself is the search term."""
    subject = subject.strip()
    return [subject] if subject else ["nature"]
