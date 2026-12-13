# Cutroom: V1

Upload raw footage, type what you want, get a finished video. Then keep chatting to change it.

```
raw talking clip  →  pauses + "um"s cut  →  punch-in zooms  →  word-by-word captions
                  →  music ducked under the voice  →  vertical, face-tracked  →  MP4 + SRT + VTT
```

## The web app

`server/static/` (index.html, app.css, app.js; plain JS, no build step). Chat-first, like Lovable: you talk, the video updates.

- **Home:** a capsule input with **+** (add clips or photos), **mic** (voice typing through the browser's own speech recognition, free) and **send**. Type what you want before the footage is ready; it runs as soon as it is. A pasted video link works too. Drag and drop anywhere.
- **Studio:** chat on the left (each edit shows as a version card, with the Claude cost per reply), the video on the right with a Preview / HD badge, the cut timeline and a strip of every version (click to watch, "Use this" to go back). The quick preview shows within seconds and the HD version replaces it in place.
- **Export menu:** MP4, captions, YouTube / square / vertical, thumbnail, GIF, MP3, timeline file, title + hashtags. **Share** makes a public watch page.
- **Edit by hand** (hidden by default): transcript word cutting, the raw recipe, webhook. **Brand kit & styles** in the sidebar.
- Works on phones: a Chat / Video switch and a slide-out project list. The access key is asked once on a lock screen.

## The spine

| Part | What it does | Code |
|---|---|---|
| Storage & upload | originals, renders, projects/versions/messages | `server/store.py` (Supabase or local disk) |
| Understanding | words with exact timestamps (Whisper), fillers, sentences, loudness every 20 ms, face position, exposure/colour stats | `engine/analyze.py` |
| **The recipe (EDL)** | one JSON that describes the whole edit; chat, manual edits and the API all change only this | `engine/edl.py` |
| Planner | recipe + analysis → exact cuts, timings, zooms, caption words | `engine/planner.py` |
| Brain | chat message → edit operations → new recipe | `brain/` (Claude, or the free local brain) |
| Renderer | plan → video (reframe/zoom warp, colour LUT, transitions, captions, logo) + audio (micro-faded cuts, ducking, two-pass loudness) | `engine/render.py`, `engine/captions.py` |
| Queue | renders in the background, progress reported | `server/jobs.py` |

## V1 features: all built and tested

- **Import:** videos, photos, several clips joined in order; any codec, phone variable-frame-rate, HDR → standard working format.
- **Cutting:** silence removal (adapts to the room's noise), filler words (um/uh always; "like", "you know" only when used as padding), jump cuts, trim, cut by word/phrase/sentence/time, retake removal, target length ("make it 30 seconds": drops the weakest sentences and keeps the hook and the ending).
- **Audio:** loudness to the platform target (−14 LUFS), voice clean-up (rumble cut, light compression), music beds with automatic ducking, fades, no clicks at cuts.
- **Captions:** word-level timing; styles `pop` (active word highlighted and popped), `karaoke`, `bold`, `boxed`, `minimal`; colour, size, position; burned in, plus SRT/VTT files.
- **Framing:** auto reframe to 9:16 / 1:1 / 4:5 / 16:9 following the face; punch-in zooms on cuts and on emphasised words.
- **Colour:** auto exposure and white balance; brightness, contrast, saturation, warmth.
- **Speed, transitions** (cut / crossfade / dip to black or white), fade in/out, **logo** overlay.
- **Platforms:** TikTok, Reels, Shorts, YouTube, square, 4:5, each with its own size, loudness and safe zones.
- **Chat editing:** every message makes a new version; undo; restore any version; a summary of what changed.

## V2 features (built and tested)

- **Story & pacing:** hook-first (strongest line moved to the start), pace presets (calm / normal / fast / hyper), pattern interrupts, J/L cuts, bad-take dropping (too dark / too short / blurry and silent), "make 3 shorts" from the best moments, "give me 3 versions" (Bold & punchy, Clean & calm, Cinematic).
- **Time effects:** speed ramps on a phrase, freeze frames, reverse/boomerang, Ken Burns on photos.
- **Look:** colour looks (cinematic, teal & orange, warm, cool, vintage, B&W, vibrant, moody, pastel), film grain, vignette, VHS, film.
- **Camera & people:** stabilization (vidstab), rotation/levelling, background blur or colour replacement (people only), green screen, face blur.
- **Transitions:** zoom, whip, slide, spin, glitch (+ crossfade, dips).
- **Graphics:** title card, lower-third name tag, end card / call to action, progress bar, keyword emojis, image pop-ins, captions that move off the face.
- **Audio:** noise clean-up and voice polish, profanity bleep, auto sound effects (whoosh, pop, ding, riser, impact: synthesised, no licensing), music looped on bar lines, zooms snapped to the beat.
- **Outputs:** other platforms (YouTube 16:9, square, 4:5, vertical), GIF, MP3, smart thumbnail (face + title), OpenTimelineIO timeline (opens in Resolve/Premiere/Final Cut), title + description + hashtags + chapters, 720p–4K, public share page.
- **Editing:** click a word in the transcript to cut or restore it, timeline strip, "cut this / zoom here / freeze here" use the paused moment, brand kit (auto-applied to new videos), saved styles ("save this style as X" / "use style X").
- **Infra:** import from a link, webhooks on render done/failed, **MCP server** at `/mcp` (Streamable HTTP, `Authorization: Bearer <access key>`): tools `list_projects`, `create_project_from_url`, `get_project`, `edit_video`, `export_video`, `get_transcript`.

### Not built yet (each needs an account/key you don't have yet)
Google Drive / Dropbox pickers (app keys), auto-tagging + footage search (Gemini or Twelve Labs), stock b-roll (Pexels key), AI images (fal.ai), AI voiceover (ElevenLabs), speaker identification (Hugging Face token for pyannote), licensed-music checks (ACRCloud), upload moderation (Hive/AWS), caption translation and Claude-written scripts (needs Anthropic credit). Also still to come: split screen / picture-in-picture, speaker-follow, screen-recording cursor zooms, montage from silent b-roll, the full manual timeline editor.

Emoji images: Twemoji (CC-BY 4.0) via emoji-datasource-twitter. Fonts: Montserrat, Anton (SIL OFL).

## Fast draft previews

Every edit shows up twice: a **quick preview in a few seconds**, then the **full-quality render** in the background.

- **Draft:** 540×960 (or 960×540), drawn from a 720p working copy of the footage (`master_720.mp4`, made at upload and on the fly for older projects; it decodes about 3× faster than the 1080p master), fastest encode, one-pass loudness. Stabilization and background blur/replacement are left to the full render. Locally a 24 s clip drafts in about 4.7 s versus 24 s for the old full render.
- **Audio renders in parallel with the video** in both modes, which also made the full render about 20% faster.
- **Job flow:** `queued → rendering → draft` (preview ready, full render running) `→ done`. If a newer edit arrives, the full render stops within about 3 seconds and the version ends as `superseded`, keeping its preview. Variations ("give me 3 versions", shorts) never replace each other.
- API: each version has `draft_video_url` / `draft_poster_url` next to `video_url`. Set `CUTROOM_DRAFTS=0` to switch drafts off.

## Live on Modal (production)

Every push to `main` runs the tests, then deploys with `modal deploy modal_app.py` (GitHub Action).

- **App:** UI + API (`web`), `prepare_job` and `render_job` each run in their own Modal container and scale to zero.
- **Files:** Modal Volume `cutroom-data`. **Rows:** Supabase. **Keys:** Modal Secret `Videoeditor`.
- **Lock:** the app asks for an access key (stored in Supabase table `app_config`, key `access_key`).
- **Cost guard rails:** at most 3 render containers and 2 web containers, 30-minute job timeout, 1 retry.
- GitHub needs only `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` (repository secrets).

## Run it locally

```bash
# needs ffmpeg on PATH (with libass), Python 3.11+
pip install -r requirements.txt
cp .env.example .env            # optional: add ANTHROPIC_API_KEY and the Supabase service key
uvicorn server.app:app --port 8000
# open http://localhost:8000 : upload a clip, wait for the first edit, then chat
```

Or with Docker: `docker build -t cutroom . && docker run -p 8000:8000 --env-file .env cutroom`

Without a server:

```bash
python scripts/cutroom.py my_clip.mp4 -o edited.mp4 --say "karaoke captions, chill music, 30 seconds"
```

Tests (no network, no paid calls): `python -m pytest -q`

## The two brains

- **Claude** (`brain/claude.py`): used when `ANTHROPIC_API_KEY` is set. It sees the transcript (word ids + timings), the current recipe and the message, and answers with one tool call. About **$0.01 or less per message** for a one-minute video on Claude Sonnet 5.5 (~2.5k tokens in, ~300 out).
- **Free local brain** (`brain/local.py`): rules for the common requests ("30 seconds", "karaoke captions", "no music", "cut the part where I say '…'", "at 0:12 cut that", "warmer", "square", "undo"…). Used when there is no key, and as a fallback if Claude is unreachable.

## Storage

With `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` set, projects, versions and messages go to the **Videoeditor** Supabase project (tables already created, see `supabase/migrations/`). Video files stay next to the renderer (the Modal Volume in production). Without the Supabase keys, everything is saved under `.data/`.

## API (also what the future MCP server wraps)

| | |
|---|---|
| `POST /api/projects` | multipart `files[]` (+ `title`) → project; processing + first edit start automatically |
| `GET /api/projects/{id}` | project, versions (with video/poster/SRT/VTT URLs), messages |
| `POST /api/projects/{id}/chat` | `{"message": "make it 30 seconds"}` → reply + new version (renders in background) |
| `POST /api/projects/{id}/versions` | `{"edl": {...}}` or `{"ops": [...]}`: manual/API edits |
| `POST /api/projects/{id}/versions/{vid}/restore` | go back to any version |
| `POST /api/projects/{id}/assets/logo` · `/assets/music` | upload a logo or your own music |
| `GET /api/projects/{id}/transcript` | words, what's cut, the current plan |

## Known V1 limits (honest list)

- Music: three placeholder beds synthesised locally (upbeat, chill, cinematic) plus your own upload. A licensed library is the next step.
- Rendering runs on CPU (about real-time for a 1080×1920 short on 2 cores); drafts make a change visible in seconds.
- Uploads go through the web function, which has a 150-second request limit: very large files on slow connections can time out (direct-to-storage uploads are a V2 item).
- Speech-to-text model `small.en` is English-only; set `CUTROOM_WHISPER_MODEL=small` for other languages.
- The UI is deliberately ugly. It exists to see the engine work.
