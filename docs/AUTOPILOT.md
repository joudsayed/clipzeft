# Autopilot: campaign in, clips posted daily (design)

Status: design only. Nothing here is built yet, and nothing posts anywhere until the open decision at the end is made.

The goal is consistent daily posting without having to remember it. Clipzeft already does the hard middle (VOD → transcript → Claude picks → split layout → export → post text with hashtags). Autopilot adds the two ends: finding new footage for each campaign, and getting the finished clips onto TikTok and Instagram on a schedule.

## What the platforms allow (checked December 2026)

| Piece | What's allowed | What it means here |
|---|---|---|
| **Content Rewards campaigns** | No API for clippers. Campaigns are listed on the public Discover page at contentrewards.com/discover; third-party scrapers read that public page. Joining and submitting happen in Whop while signed in. Links must be submitted **within 30 minutes of posting**, and "reused content" is a listed rejection reason. | Clipzeft can *suggest* campaigns from the public page, but joining and submitting the link stay with you. Any automatic post has to happen at a time you can submit within 30 minutes. |
| **TikTok direct post** (Content Posting API, `video.publish`) | "All content posted by unaudited clients will be restricted to private viewing mode." Lifting that needs TikTok's audit, which personal tools don't get. | Not usable: posts would be private. |
| **TikTok upload as draft** (`video.upload`, inbox upload) | The video lands in your TikTok inbox; you tap the notification to finish and post. Limits: 6 requests a minute per user, at most 5 pending drafts per 24 hours. No audit or private-only limit is mentioned. Needs a TikTok developer app with the Content Posting API. | Usable. Clipzeft sends the draft at your chosen time; you tap, add a trending sound, post, and submit the link. About a minute a clip. |
| **Instagram Reels** (Instagram API with Instagram Login, `instagram_business_content_publish`) | Needs a professional (Business or Creator) account. 100 API-published posts per 24 hours. `media_type=REELS` with a video URL that is publicly reachable at publish time. Your own account can be used while the Meta app is in development mode with you as a tester (worth confirming when building). | Usable for real auto-posting. Needs a temporary public link for each video (or Meta's resumable upload), and you still submit the link to Content Rewards within 30 minutes. |
| **YouTube Shorts** (YouTube Data API `videos.insert`) | Videos uploaded from unverified API projects created after 28 July 2020 are locked to private until Google audits the project. | Not usable without an audit. |

Sources: TikTok [Content Posting API: get started](https://developers.tiktok.com/docs/en/content-posting-api-get-started) and [upload to inbox](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video); Meta [Instagram content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/); Google [YouTube videos resource](https://developers.google.cn/youtube/v3/docs/videos?hl=en); Content Rewards [FAQ](https://contentrewards.com/faq).

## The daily loop

```
               (you, once per campaign)            (Clipzeft, every hour while the Mac is awake)
 Join campaign on Whop ──▶ Campaign preset in Settings ──▶ Watch approved creators' YouTube channels
                           + creator channel links              │ new VOD or finished stream
                           + daily target (e.g. 2 clips)        ▼
                                                        Download section ▶ transcribe ▶ Claude picks
                                                        ▶ facecam split ▶ auto-approve clips scoring ≥ 75
                                                        ▶ export ▶ fill the next free posting slots
                                                                │ at each slot time
                                        ┌───────────────────────┴────────────────────────┐
                                  TikTok: send as draft                       Instagram: publish (optional)
                                  you tap, add sound, post                    Clipzeft shows the post link
                                        └───────────────┬────────────────────────────────┘
                                        Notification: "Submit to <campaign> by 19:30"
                                        (link copied; the 30-minute timer already exists)
```

### 1. Campaign intake
- Each campaign preset gets **creator channels** (YouTube links of the approved creators) and a **daily target** per platform.
- Optional: a "Suggested campaigns" list read from the public Discover page (gaming category, your platforms, budget left, pay per 1,000 views). You decide which to join on Whop; Clipzeft never signs in to Whop.

### 2. Watching for footage
- Every hour, `yt-dlp --flat-playlist` lists the newest uploads and past streams on each creator channel. Anything newer than the last check, and not already in the library, is queued with that campaign.
- Long VODs: only the section around the highest chat and loudness activity is downloaded first (the app already supports sections), so an 8-hour stream doesn't cost an 8-hour download.

### 3. Hands-off clipping
- Uses everything in this branch: hot spots, the comparison pass, facecam split layouts.
- Clips scoring at or above the campaign's threshold (default 75) are approved automatically, up to the daily target, never two from the same minute of a stream, and never a clip that overlaps one already posted for that campaign (to avoid "reused content" rejections).
- The campaign checklist still applies: autopilot only exports for campaigns where you've ticked "OK to export automatically", since you're vouching for the rules.

### 4. Scheduling and posting
- Posting slots per platform (for example 13:00 and 19:00 in your audience's time zone). Exports fill the next free slots on the existing Posting schedule calendar.
- At slot time, depending on the decision below: a TikTok draft is sent, an Instagram Reel is published, or (as today) you get a notification with the text copied.
- After each post, the existing 30-minute submission timer starts. Submission stays manual because Content Rewards has no API and it needs your Whop sign-in.

### 5. Running it
- Autopilot runs inside the Clipzeft app, so the app has to be open. An optional "Open Clipzeft at login" switch installs a macOS LaunchAgent (you turn it on).
- A MacBook Air with the lid closed sleeps, so the watcher pauses. Keeping it plugged in and awake (or using `pmset` to wake it before posting slots) keeps the schedule.
- A morning summary notification: what was found overnight, what's queued, and anything needing you.

## Risks
- **Campaign rules.** Some campaigns ban automated posting or require platform-native edits. Autopilot is per campaign and off by default.
- **Platform spam signals.** Posting identical-looking clips on a fixed timer can be treated as unoriginal content. Slots get a few minutes of random jitter, and headings and captions stay varied.
- **Wrong footage.** Only channels listed as approved creators are watched, and the existing approved-creator warning becomes a hard stop in autopilot.

## The open decision
How should clips reach TikTok and Instagram?
1. **Drafts you finish (recommended):** TikTok drafts to your inbox (and Instagram either auto-published or prepared). You tap, add a trending sound, post and submit. About a minute per clip, and it keeps you inside the 30-minute submission window.
2. **Fully automatic Instagram, TikTok drafts:** Instagram Reels publish themselves at slot times; you still submit links within 30 minutes, so slots must be times you're free.
3. **Prepare only:** no platform connections. Clipzeft finds, cuts, exports and schedules; you post from your phone when the reminder fires (what the app does today, minus the clipping work).

Options 1 and 2 need a TikTok developer app and a Meta developer app in your name, which you create and sign in to.
