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

## Host the web page online (Cloudflare Pages + Tunnel)

The page in `web/` can be hosted on its own; it talks to your SEMAR server, which
keeps rendering videos on your machine.

1. Copy `.env.example` to `.env` and set a long `SEMAR_PASSWORD`. The server
   then asks for it on every API call; video links are signed and expire after 6 hours.
2. Give the server a public HTTPS address with a Cloudflare Tunnel:
   - quick, no account (address changes on restart): `docker compose --profile quick-tunnel up -d`,
     then `docker compose logs quick-tunnel` shows the `https://….trycloudflare.com` address;
   - stable, on your own domain: create a tunnel in Cloudflare Zero Trust pointing at
     `http://semar-studio:8080`, put its token in `CLOUDFLARE_TUNNEL_TOKEN`, then
     `docker compose --profile tunnel up -d`.
3. Deploy the page: `npx wrangler pages deploy web --project-name semar-studio`.
4. Set `SEMAR_ALLOWED_ORIGINS` in `.env` to the Pages address (e.g. `https://semar-studio.pages.dev`)
   and run `docker compose up -d` again.
5. Open the Pages address, enter the tunnel address and the password.

To skip typing the server address, set `window.SEMAR_DEFAULT_SERVER` in `web/config.js`.
Without `SEMAR_PASSWORD` (for example with `./run.sh`), the app is open; keep it on 127.0.0.1 then.

## Layout

```
app/main.py            FastAPI routes and static files
app/security.py        password, signed media links, login throttling
app/tasks.py           background pipeline and task state (storage/tasks/<id>/)
app/services/llm.py    script + keyword generation
app/services/voice.py  Edge TTS
app/services/subtitle.py  subtitle timing and rendering
app/services/material.py  Pexels / Pixabay / local files
app/services/video.py  ffmpeg assembly
web/                   the single-page UI
```
