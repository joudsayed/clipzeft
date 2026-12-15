# Clipzeft

A local clipping app for your Mac. Drop in a stream VOD (or paste a YouTube link) and it:

1. transcribes it **on your Mac** with Whisper (word-level timestamps),
2. measures loudness spikes, YouTube live-chat spikes, laughter and hype talk, and marks the hottest moments,
3. asks **Claude, through your own Claude plan** (Claude Code), for the best moments, each with a score, a reason, a hook heading and a post caption, then has Claude compare all the candidates side by side and keep the best,
4. finds the streamer's facecam and lays clips out as a split screen (facecam on top, gameplay below),
5. lets you review, trim, fix captions, pick a layout and style, then
6. exports clean **1080×1920 MP4s** with burned-in word-by-word captions and a heading, plus ready-to-paste post text with your campaign hashtags.

No subscription, no watermark, nothing uploaded anywhere except the transcript text sent to Claude (and YouTube downloads).

---

## What you need

- A Mac with Apple Silicon (M1 or newer) and macOS 14 or newer.
- A Claude plan (Pro or Max) for Claude Code.
- About 10 GB of free disk space (an hour of 1080p stream is 2–4 GB).

## Download and open

**1. Download.** On this page, click the green **Code** button, then **Download ZIP**, and double-click the ZIP to unzip it. Or, with git:

```bash
git clone https://github.com/joudsayed/clipzeft.git
```

**2. Set up (once, about 10 minutes).** Open **Terminal** (⌘ Space, type *Terminal*, Enter), type `cd ` followed by a space, drag the Clipzeft folder onto the Terminal window, press Enter, then run:

```bash
bash setup.sh
```

It installs everything Clipzeft needs (Homebrew, ffmpeg, Python, the Whisper model, Claude Code) and runs a health check. If Claude Code isn't signed in yet, run `claude`, sign in with your Claude account, then type `/exit`.

**3. Open Clipzeft.**

```bash
bash start.sh
```

Or double-click **Clipzeft.command** in the folder (if macOS blocks it the first time, right-click it and choose **Open**). Clipzeft opens in a new browser tab at <http://127.0.0.1:8484>. Keep the Terminal window open while you use it; press Ctrl+C to stop.

The first time, open the **Health** tab. Every row should be green. **Test Claude** sends a tiny prompt to confirm your plan works.

### Updating

When a new version is on GitHub (whether you used git clone or the ZIP download), a bar appears under the top bar. Press **Update and restart**: Clipzeft downloads the new code, restarts, and reloads the page. Your videos, clips, post log and settings stay as they are. You can also check by hand in **Settings → Updates**, or turn off the automatic check there.

If the app can't update itself (for example, you edited its files), close it and run this in the Clipzeft folder:

```bash
git pull
bash setup.sh
bash start.sh
```

## Make it yours (first run)

Clipzeft ships with no campaigns and never asks which accounts you post from, so anyone can use it for their own channels.

1. For each clipping campaign you join, open **Settings → Campaigns → New campaign** and fill in its required hashtags, approved creators, the rules for Claude's headings, and the export checklist. The new campaign starts from a general checklist of common clipping rules; edit it to match the campaign's real rules.
2. Optional: pick caption and heading styles, and draw a crop layout for each streamer you clip (review screen → Style → Edit crop…).

All of this is saved in `settings.json` on your own Mac. It's git-ignored, so it's never shared when you share or update the code.

---

## Using it

**1. Add a video (Library tab).**
- **Choose video file…** uses the file where it is, with no copying. Dragging a file onto the page also works, but that copies it into your library.
- **YouTube link**: optionally download only a section (e.g. `1:00:00` to `2:00:00`) of long VODs. Tick *live chat replay* to use chat spikes as a hype signal.
- Pick the **campaign**, how many clips, the length range (default 20–60 s) and, optionally, **what to look for** ("funny moments with chat", "clutch plays").

**2. Wait for processing.** Download → find facecam → transcribe → loudness/chat → Claude picks → Claude compares. One job runs at a time so a fanless Air doesn't throttle. Everything is cached, so quitting halfway and starting again resumes instead of redoing work.

**3. Review (click the video).** Clips are sorted by score.
- Play the 9:16 preview. It shows the real captions and heading.
- Trim with the handles on the timeline (they snap to word edges; hold **Option** to turn snapping off), the ± buttons, or the **I**/**O** keys at the playhead.
- **Text tab**: edit the heading (wrap words in `*stars*` to colour them), click any caption word to fix it, hide it, add an emoji pop, or start/end the clip there. **Find and replace** fixes a name everywhere in the video.
- **Style tab**: layout, caption and heading style, size and height, **Cut dead air**, **Punch-in zoom on big reactions**, a sound on emoji pops (your own files in the SFX folder).
- **Find facecam** looks for the streamer's facecam and switches every clip from the video to a split layout (facecam on top, gameplay below). New videos do this automatically unless their channel already has a saved layout; it's saved as an *Auto split* layout tied to the channel, so the next VOD from the same streamer reuses it. A streamer who fills the whole frame keeps the centre crop.
- **Edit crop…** opens the crop editor: drag the facecam and gameplay boxes once, name the layout, and tick *Use automatically for new videos from <channel>*.
- **Safe zones** shows where TikTok/Reels buttons and captions cover the video.
- **Exact preview** renders a half-size MP4 through the real export pipeline.

**4. Export.** Approve clips (**A**), then **Export approved**. Tick the campaign's rules checklist and the MP4s land in your export folder, each with a `.txt` of its post text.

**5. Plan your posts.** The **Library** page is your dashboard. Exported clips wait in **Ready to post**; drag one onto a day and time in the **Posting schedule** calendar (drag it again to move it, or back to Ready to post to unschedule; click it to type an exact time). **Up next** above the calendar shows the next two clips due and how long until each. You get a macOS notification when a scheduled clip is due.

**6. Post.** Press **Copy text** in Up next (or **Copy post text** on the Exports tab), post in the TikTok/Instagram/YouTube app, then pick the platform and press **Posted**. A 30-minute timer starts for submitting the link to the campaign (e.g. on Content Rewards). You get a macOS notification at 25 minutes and when time's up, even if the browser is closed. The **Post log** tab keeps a record.

**7. Or let Autopilot do it.** In **Settings > Autopilot**, connect Instagram and TikTok, give each campaign its creator channels and switch it on. Clipzeft then checks the channels every hour, clips new streams, picks the best clips, exports them and posts at your slot times: Instagram Reels publish themselves and TikTok clips arrive as drafts in your TikTok inbox. You still submit links to the campaign within 30 minutes. Setup steps: [docs/AUTOPILOT.md](docs/AUTOPILOT.md).

### Keyboard shortcuts (review screen)

| Key | Action |
|---|---|
| Space | Play / pause |
| ↑ / ↓ (or K / J) | Previous / next clip |
| A | Approve (press again to undo) |
| X | Reject |
| I / O | Set clip start / end at the playhead |
| S | Safe zones on/off |
| L | Loop on/off |

---

## Campaign rules: how the app helps

| Rule | What the app does |
|---|---|
| Required hashtag | Each campaign preset has required hashtags that are **always** appended to the post text, even if you edit the caption. |
| Approved footage only | Campaign presets list approved creators; YouTube videos from another channel get a warning on the video and in the export dialog. Each clip only ever uses one source. |
| No AI video/voice, fake reactions, added noise, slideshows | The app has no AI voice or generated footage features. Sound effects are only your own files. |
| No logos, no watermark removal | The app never adds logos or watermarks and has no watermark-removal tool. |
| Nothing negative about the streamer/brand | Each campaign has rules that go into Claude's instructions (e.g. "never imply the character is AI"), and Claude re-checks every heading and caption against them before answering. You review every heading. Swear words in captions are censored (f*ck) for brand campaigns; switch it per campaign in Settings. |
| 30-minute submission | Timer + macOS notifications after you mark a clip as posted. |
| Distinct edits | Headings, captions, crops, trims, dead-air cuts and zooms make each export your own edit. |

Posting itself is manual on purpose (TikTok's API won't approve tools like this, and posting in-app gets you trending sounds). There is no view or engagement manipulation of any kind.

---

## Where your stuff lives

| What | Where |
|---|---|
| Your campaigns, presets, API key, folders | `settings.json` in this folder. Git ignores it. |
| Library database, downloads, transcripts, caches | `~/Clipzeft/` |
| Exported clips + post text | `~/Clipzeft/Exports/<date> <campaign>/` (change in Settings) |
| Your sound effects | `~/Clipzeft/SFX/` |
| Whisper models | `~/.cache/huggingface/` |

Deleting a video in the app removes its project folder and its copied upload. It never touches the original file you chose with **Choose video file…**, and never deletes exports.

---

## Decisions on the open questions

- **Frontend.** Plain JavaScript modules using Preact + htm (vendored in `app/static/vendor`), served by the Python app. No Node, no build step: edit a file and reload the page.
- **Storage.** `~/Clipzeft/`, outside the repo, so a `git pull` or a fresh clone never touches your media.
- **Claude.** `claude -p` runs with `--model sonnet --effort medium`, `--tools ""` (no tools), `--setting-sources ""` (none of your personal CLAUDE.md, hooks or plugins), and `--json-schema` so answers come back as validated JSON. Transcripts go in parts of about one hour (~15k tokens) with a minute of overlap; results are deduplicated, snapped to word boundaries and kept within your length range. Answers are cached, so re-opening never re-spends your plan. Failures (not installed, not logged in, usage limit, bad output) show a plain-English message; bad output and busy errors retry automatically. Opus and Haiku, and an optional Anthropic API key fallback, are in Settings → Claude.
- **Default styles.** The app itself is olive green on black and dark grey. The exported videos default to bold, high-contrast captions that read on any footage: *Zeft Mint* captions (Montserrat Black, current word in mint) and the *Zeft Slab* heading. Also included: Mint Box, Comic Pop, One Word and Clean captions, plus White Card, Outline and Sticker headings.

## How fast is it? (MacBook Air M5)

Measured on a real 1-hour stream section:

| Step | Time |
|---|---|
| Download 1 hour of 1080p60 from YouTube (section) | ~4.5 min |
| Transcribe 1 hour (Large v3 Turbo) | ~3.5 min |
| Claude picks clips from 1 hour (Sonnet, medium effort) | 4–11 min (it varies with Claude's load) |
| Export a 20–50 s clip (1080×1920, 60 fps) | ~7–15 s |

For faster picks, set Settings → Claude → Thinking effort to **Low**. While Claude works, the queue shows how long it has been thinking.

An 8 GB M1 defaults to the *Small (English)* Whisper model; expect transcription and exports to take roughly 2–3× longer.

---

## Troubleshooting

- **"Claude Code isn't logged in"**: run `claude` in Terminal, sign in, `/exit`, then press **Retry** in the app's queue.
- **"You've hit your Claude plan's usage limit"**: wait for the reset, or add an API key under Settings → Claude.
- **YouTube download fails**: run `bash setup.sh` again (it updates yt-dlp). Private, members-only and still-live videos can't be downloaded.
- **Transcription ran out of memory** (8 GB Macs): Settings → Transcription → *Small, English only*.
- **The video won't play in the review screen**: press **Retry** on the video. The app makes a browser-friendly copy for unusual formats.
- **Port 8484 is busy**: the app picks the next free port and prints it in Terminal.
- **Anything else**: the Terminal window shows the technical details of the last error.

## Known limitations

- Captions are drawn as images in Python because Homebrew's ffmpeg no longer includes the subtitle renderer (libass). It's exact but adds a few seconds per export.
- Emoji with skin tones or combined emoji (👨‍👩‍👧) show as their base emoji.
- Laughter and hype are detected from the transcript ("haha", "lmao", "no way", "let's go"), not from audio. Scene-change detection isn't used: gameplay cuts constantly, so it adds noise rather than signal.
- Autopilot can publish Instagram Reels by itself, but TikTok only takes drafts (TikTok lets unaudited apps post privately only), and submitting links to Content Rewards stays manual. See [docs/AUTOPILOT.md](docs/AUTOPILOT.md).

## Changing things (with Claude Code)

| File | What's in it |
|---|---|
| `app/prompts.py` | The instructions Claude gets when picking clips |
| `app/config.py` | Default campaigns, caption/heading styles, layouts, settings |
| `app/captions.py` | How captions and headings are drawn |
| `app/render.py` | The ffmpeg export pipeline (layouts, zooms, encoding) |
| `app/pipeline.py` | The processing steps (download → transcribe → signals → Claude) |
| `app/analyze.py` | Transcript formatting, chunking, clip validation and snapping, the comparison pass |
| `app/signals.py` | Loudness, chat, laughter and hype signals, and the hot-spot list Claude checks first |
| `app/facecam.py` | Finding the facecam (OpenCV's YuNet face detector, model in `assets/models`) |
| `app/autopilot.py` | Autopilot: watching channels, picking clips, posting slots |
| `app/social.py` | Posting to Instagram (Reels) and TikTok (inbox drafts) |
| `app/main.py` | The web server's API |
| `app/update.py` | Checking GitHub for a new version and updating in place |
| `app/static/js/` | The interface (one file per screen) |

```
Browser (Preact UI) ──HTTP──▶ FastAPI app (127.0.0.1 only)
                                 ├─ job queue (one job at a time, resumable)
                                 ├─ yt-dlp ─▶ ~/Clipzeft/projects/<id>/
                                 ├─ ffmpeg (probe, audio, VideoToolbox export)
                                 ├─ mlx-whisper (separate process) ─▶ cached transcript
                                 ├─ claude -p (your plan) ─▶ clip candidates (JSON)
                                 └─ Pillow ─▶ caption/heading images ─▶ ffmpeg overlay
```

The face detection model in `assets/models` is YuNet from OpenCV Zoo (MIT licence, next to it). Fonts in `assets/fonts` are under the SIL Open Font License (Luckiest Guy: Apache 2.0); licence files sit next to them.
