# Autopilot: new streams in, clips posted every day

Autopilot watches each campaign's creator channels, clips new videos, picks the best clips, exports them and posts them at your slot times: **Instagram Reels publish themselves, TikTok clips arrive as drafts in your TikTok inbox.** You still submit each post's link to the campaign within 30 minutes; Clipzeft sends a Mac notification and runs the usual 30-minute timer.

Everything is **off until you switch it on**: Autopilot as a whole (Settings > Autopilot), each campaign (Settings > Campaigns), and each platform per campaign.

## How a day runs

```
 every hour (while Clipzeft is open)          at each slot time (13:00, 18:00, 21:30 by default)
 ─────────────────────────────────            ──────────────────────────────────────────────────
 creator channels ─▶ new VOD found             Instagram: Reel published with the post text + hashtags
   ─▶ download ─▶ transcribe ─▶ Claude picks      ─▶ notification "Submit the link to <campaign> by 19:32"
   ─▶ facecam split ─▶ best clips approved         ─▶ 30-minute timer starts
   ─▶ export ─▶ next free slot                 TikTok: draft lands in your inbox
                                                  ─▶ open TikTok, paste the caption, add a sound, post
```

- **Watching.** Every hour (you can change it) yt-dlp lists the newest uploads and past streams on each channel in the campaign's *Creator channels*. The first check of a channel only takes its newest video, so it never clips a whole back catalogue. Streams still live are skipped until the VOD is ready; videos under 5 minutes are ignored.
- **Picking.** Once Claude has found clips, Autopilot approves the highest-scoring ones at or above the campaign's *Lowest score to use* (75 by default), never two that overlap, and at most *Most clips to use from one video* (3). Videos you add yourself are never touched.
- **Scheduling.** Each export takes the next free slot: at most one clip per slot across all campaigns, at most *Clips to post per day* for each campaign, and each time shifted by up to 10 minutes either way so posts don't land on the same minute every day. You can see and stop any of them under *What Autopilot is doing* in Settings > Autopilot (**Don't post**).
- **Posting.** If the Mac was asleep or Clipzeft was closed at a slot and it's more than 3 hours late, the clip moves to the next free slot instead of posting at an odd hour. A failed post is tried again after 30 minutes, up to 3 times (3 hours later when TikTok's limit of 5 waiting drafts is full), and you get a notification each time.

Turning a campaign's Autopilot on means you're happy for its clips to be exported without ticking the export checklist each time, so read the checklist once before you do.

## Setting it up (your steps)

These need your own accounts, so Clipzeft can't do them for you.

### Instagram (publishes by itself)
1. Your Instagram account must be a **professional account** (Business or Creator): Instagram app > Settings > Account type and tools.
2. At developers.facebook.com, create an app (type: Business), add the **Instagram** product and choose *API setup with Instagram login*.
3. Add your Instagram account under *Generate access tokens* (add it as an Instagram tester in App roles if asked, then accept the invite in Instagram > Settings > Apps and websites). Make sure the permissions include `instagram_business_basic` and `instagram_business_content_publish`.
4. Generate the token, copy it, and paste it in **Settings > Autopilot > Instagram**, then press **Save and test**. It should say *Connected as @yourname*. Clipzeft renews the token every week, so it doesn't expire after 60 days.
5. Run `brew install cloudflared`. Instagram downloads each video from a web link; for each post Clipzeft opens a temporary Cloudflare link to that one file at a random address and closes it once Instagram has the file (usually under a minute). Nothing else on your Mac is reachable through it.
   - If you'd rather not use a temporary link, use a *Facebook Login* token for an Instagram account linked to a Facebook Page and pick that token type in Settings; the file is then uploaded straight to Meta.
6. Unconfirmed: Meta may want the app *published* (App review) before API posts are public. If test posts don't appear, that's why; tell Claude and it will look at it with you.

### TikTok (drafts in your inbox)
1. At developers.tiktok.com, create an app and add **Login Kit** (platform: Desktop) and **Content Posting API**. Add the scope `video.upload`.
2. Under Login Kit, add this redirect address exactly: `http://localhost:8484/api/autopilot/tiktok/callback/` (Settings > Autopilot shows it with your port).
3. Copy the app's **client key** and **client secret** into Settings > Autopilot > TikTok and press **Save settings**.
4. Press **Connect TikTok**, sign in to TikTok in the new tab and allow access. The tab then says *TikTok is connected to Clipzeft*.
5. Unaudited apps can still upload drafts to your own inbox; while the app is in sandbox mode, add your TikTok account as a target user.

### Each campaign
In Settings > Campaigns, for each campaign: add the **creator channels** (YouTube or Twitch channel links of the approved creators), switch on **Clip and export this campaign's new videos automatically**, pick clips per day and the lowest score, and tick Instagram and/or TikTok. Then switch **Autopilot on** in Settings > Autopilot and set your slot times. Pick slot times when you're free to submit links within 30 minutes.

### Keeping it running
Autopilot runs inside Clipzeft, so the app has to be open and the Mac awake. A MacBook with the lid closed sleeps; keep it plugged in with the lid open, or use *Energy* settings so it doesn't sleep, at the times you post.

## What the platforms allow (checked December 2026)

| Piece | What's allowed | What it means here |
|---|---|---|
| **Content Rewards campaigns** | No API for clippers. Campaigns are listed on the public Discover page at contentrewards.com/discover; third-party scrapers read that public page. Joining and submitting happen in Whop while signed in. Links must be submitted **within 30 minutes of posting**, and "reused content" is a listed rejection reason. | Clipzeft can *suggest* campaigns from the public page, but joining and submitting the link stay with you. Any automatic post has to happen at a time you can submit within 30 minutes. |
| **TikTok direct post** (Content Posting API, `video.publish`) | "All content posted by unaudited clients will be restricted to private viewing mode." Lifting that needs TikTok's audit, which personal tools don't get. | Not usable: posts would be private. |
| **TikTok upload as draft** (`video.upload`, inbox upload) | The video lands in your TikTok inbox; you tap the notification to finish and post. Limits: 6 requests a minute per user, at most 5 pending drafts per 24 hours. No audit or private-only limit is mentioned. Needs a TikTok developer app with the Content Posting API. | Usable. Clipzeft sends the draft at your chosen time; you tap, add a trending sound, post, and submit the link. About a minute a clip. |
| **Instagram Reels** (Instagram API with Instagram Login, `instagram_business_content_publish`) | Needs a professional (Business or Creator) account. 100 API-published posts per 24 hours. `media_type=REELS` with a video URL that is publicly reachable at publish time. Your own account can be used while the Meta app is in development mode with you as a tester (worth confirming when building). | Usable for real auto-posting. Needs a temporary public link for each video (or Meta's resumable upload), and you still submit the link to Content Rewards within 30 minutes. |
| **YouTube Shorts** (YouTube Data API `videos.insert`) | Videos uploaded from unverified API projects created after 28 July 2020 are locked to private until Google audits the project. | Not usable without an audit. |

Sources: TikTok [Content Posting API: get started](https://developers.tiktok.com/docs/en/content-posting-api-get-started) and [upload to inbox](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video); Meta [Instagram content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/); Google [YouTube videos resource](https://developers.google.cn/youtube/v3/docs/videos?hl=en); Content Rewards [FAQ](https://contentrewards.com/faq).

## Not built yet
- Suggesting new Content Rewards campaigns from their public Discover page. You still join campaigns on Whop and paste the creator channels yourself.
- Downloading only the busiest section of very long VODs first (today the whole VOD is downloaded, as when you add one by hand).
- Opening Clipzeft at login (a macOS LaunchAgent) and a morning summary notification.
- YouTube Shorts: Google keeps uploads from unaudited apps private, so it isn't offered.

## Risks
- **Campaign rules.** Some campaigns ban automated posting or want native edits (sounds, text added in the app). Autopilot is per campaign and off by default; check each campaign's rules before switching it on.
- **Platform spam signals.** Posting on a fixed timer can look automated. Slot times are shifted a few minutes, one clip per slot, and headings and captions vary per clip.
- **Wrong footage.** Only the channels you list are watched; list only the campaign's approved creators.
- **Submission window.** Content Rewards has no API, so submitting the link stays with you. Pick slot times when you can do it within 30 minutes.

