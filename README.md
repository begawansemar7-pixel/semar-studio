# SEMAR Studio

A web app that turns a topic into a finished short video, modelled on the
pipeline of [MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo):

1. **Script**: an LLM writes the voice-over (or you write your own).
2. **Keywords**: the LLM picks English search terms for stock footage.
3. **Voice-over**: Microsoft Edge neural voices (free, no key), with word timings.
4. **Subtitles**: timed from the voice, rendered with Pillow and burned in; an `.srt` is saved too.
5. **Footage**: Pexels or Pixabay stock video, or your own uploaded videos/images.
6. **Assembly**: ffmpeg crops clips to 9:16, 16:9 or 1:1, loops them to the voice length,
   and mixes in background music.

## Run

Needs Python 3.10+ and **ffmpeg** on the PATH (or `FFMPEG_PATH=/path/to/ffmpeg`).

```sh
./run.sh            # http://127.0.0.1:8080
```

Or with Docker (ffmpeg and fonts included):

```sh
docker compose up --build
```

Open the page, click **Settings**, and add:

- an LLM: any OpenAI-compatible API (OpenAI, DeepSeek, Groq, Gemini, a local Ollama at
  `http://localhost:11434/v1`), or Anthropic Claude. Optional if you write scripts yourself.
- a free Pexels and/or Pixabay key, for stock footage. Optional if you upload your own files.

Keys are saved in `storage/config.json`, or set them as environment variables
(`SEMAR_LLM_API_KEY`, `SEMAR_PEXELS_API_KEY`, `SEMAR_PIXABAY_API_KEY`, `SEMAR_LLM_PROVIDER`,
`SEMAR_LLM_BASE_URL`, `SEMAR_LLM_MODEL`).

## Extras

- Background music: put `.mp3` files in `resource/bgm/` or upload them in the page.
- Subtitle fonts: put `.ttf`/`.otf` files in `fonts/` (add a CJK font for Chinese/Japanese/Korean).
- The app has no login. It listens on 127.0.0.1 by default; put it behind auth before exposing it.

## Layout

```
app/main.py            FastAPI routes and static files
app/tasks.py           background pipeline and task state (storage/tasks/<id>/)
app/services/llm.py    script + keyword generation
app/services/voice.py  Edge TTS
app/services/subtitle.py  subtitle timing and rendering
app/services/material.py  Pexels / Pixabay / local files
app/services/video.py  ffmpeg assembly
web/                   the single-page UI
```
