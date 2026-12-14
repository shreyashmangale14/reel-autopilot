<p align="center">
  <img src="docs/images/banner.svg" alt="Reel Autopilot: download reels in bulk, queue them in Google Drive, auto-post to Instagram on schedule" width="100%">
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white">
  <img alt="Flask" src="https://img.shields.io/badge/Flask-local%20web%20apps-000000?logo=flask&logoColor=white">
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub%20Actions-scheduled-2088FF?logo=githubactions&logoColor=white">
  <img alt="Google Drive" src="https://img.shields.io/badge/Google%20Drive-queue-4285F4?logo=googledrive&logoColor=white">
  <img alt="Instagram Graph API" src="https://img.shields.io/badge/Instagram-Graph%20API-E4405F?logo=instagram&logoColor=white">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-supported-000000?logo=apple&logoColor=white">
  <img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-green">
</p>

<p align="center">
  <b>A self-hosted, $0/month pipeline that takes Instagram Reels from links → numbered files with captions and covers → a Google Drive queue → your Instagram, four times a day, while your laptop is closed.</b>
</p>

---

## Contents

- [Why](#why)
- [Features](#features)
- [How it works](#how-it-works)
- [Screenshots](#screenshots)
- [Project structure](#project-structure)
- [Quick start](#quick-start)
- [Daily workflow](#daily-workflow)
- [Reliability: what happens when something goes wrong](#reliability-what-happens-when-something-goes-wrong)
- [Configuration](#configuration)
- [FAQ](#faq)
- [Use responsibly](#use-responsibly)
- [License](#license)

---

## Why

Scheduling tools like Buffer or Later charge monthly, limit how many posts you can queue, and still need you to upload every video by hand. Browser bots that log in as you get accounts **suspended**.

Reel Autopilot takes a different route:

- 🔒 **Official Instagram Graph API only.** No password, no browser automation on instagram.com.
- ☁️ **Posting runs in the cloud** (GitHub Actions + Google Drive). Your Mac can be asleep, off or travelling.
- 💸 **Free.** It only uses free tiers.
- 🧠 **Self-healing.** Temporary errors are retried, a bad reel never blocks the queue, and nothing is ever posted twice.

## Features

| | |
|---|---|
| 📥 **Bulk downloader** | Paste reel links or profile names. Downloads 3 in parallel with automatic retries and skips anything already downloaded. |
| 🔢 **Clean numbering** | Every reel becomes `N.mp4` + `N.txt` (caption) + `N.jpg` (original cover) and simply continues from the last number. |
| ✍️ **Caption rewriting** | Keeps the original caption and swaps other pages' `@handles` on credit / follow / “edit by” lines for **your** handle. |
| 🖼️ **Original covers** | Saves the creator's own thumbnail and posts the reel with it. If a cover is missing, it picks the sharpest, brightest frame instead. |
| 🎞️ **Auto-conversion** | VP9 / odd frame rates / large files are converted to H.264 + AAC before posting, so Instagram accepts them. |
| 📤 **One-click upload** | `Upload Reels to Drive.command` moves finished reels into Google Drive and **frees the space on your Mac** once each file is safely uploaded. |
| ⏰ **Cloud scheduler** | GitHub Actions posts the next reel at 05:00, 10:00, 15:00 and 20:00 (IST by default; change the cron to taste). |
| 🗂️ **Self-tidying queue** | Posted reels move to `Posted/` in Drive. Reels Instagram rejects twice are renamed `failed-N.*` so the next one goes out. |
| 🔑 **Keyless cloud auth** | GitHub signs in to Google via Workload Identity Federation, so there's no service-account key file to leak. |
| 🖥️ **Optional local planner** | A Buffer-style web app (queue, drag to reorder, schedule, “Post now”) for when you'd rather post from your Mac. |

## How it works

<p align="center">
  <img src="docs/images/how-it-works.svg" alt="Architecture: Reel Downloader → Upload to Drive → Google Drive queue → GitHub Actions → Instagram" width="100%">
</p>

1. **Reel Downloader** (local web app, `http://127.0.0.1:8765`) downloads public reels with `yt-dlp` and saves the video, caption and cover under the next free number.
2. **Upload Reels to Drive** moves them into your Google Drive folder through the official Google Drive for desktop app, then removes the Mac copy after upload.
3. **Google Drive** is the queue: the lowest number is posted next.
4. **GitHub Actions** wakes up four times a day and runs [`cloud-poster/post.py`](cloud-poster/post.py):

   ```text
   health check (account reachable? daily limit left?)
     → download N.mp4 from Drive → convert if needed
     → share N.jpg for a moment → create Reel container with caption + cover
     → publish → mark posted → move N.* to Posted/
   ```
5. **Instagram** receives the reel through the official Content Publishing API, with the original caption and cover.

```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub Actions (cron)
    participant GD as Google Drive
    participant IG as Instagram Graph API
    GH->>IG: health check (username, publishing limit)
    GH->>GD: list queue, take lowest N.mp4
    GD-->>GH: N.mp4, N.txt, N.jpg
    GH->>GH: convert to H.264 if needed, validate cover
    GH->>IG: create REELS container (video, caption, cover_url)
    IG-->>GH: FINISHED
    GH->>IG: media_publish
    GH->>GD: mark posted=1, move to Posted/
```

## Screenshots

**Reel Downloader**: paste links, watch progress, and follow the built-in guide for grabbing a whole profile.

<p align="center"><img src="docs/images/downloader.png" alt="Reel Downloader web app" width="100%"></p>

**Reel Planner (optional)**: a local, Buffer-like queue with schedule presets, import, shuffle and history.

<p align="center"><img src="docs/images/planner.png" alt="Reel Planner web app" width="100%"></p>

## Project structure

```text
reel-autopilot/
├── reel-downloader/              # 1 · local bulk downloader (Flask + yt-dlp)
│   ├── app.py                    #     download queue, retries, numbering, caption rewrite, covers
│   ├── page.html                 #     the web UI (with a built-in "download a whole profile" guide)
│   └── Open Reel Downloader.command
├── Upload Reels to Drive.command # 2 · moves N.mp4/N.txt/N.jpg into Google Drive, frees Mac space
├── tools/
│   └── free-space.swift          #     tiny helper: evicts already-uploaded files from the Mac
├── cloud-poster/                 # 4 · runs on GitHub Actions
│   ├── post.py                   #     Drive queue → Instagram, with retries and cover handling
│   └── backfill_covers.py        #     one-off: fetch original covers for reels already in Drive
├── .github/workflows/
│   └── post-reel.yml             #     the 4×/day schedule
├── reel-planner/                 # optional local scheduler UI (Mac must be on)
├── docs/
│   ├── SETUP.md                  #     step-by-step: Meta app, Google Cloud, GitHub
│   └── DOWNLOAD-ALL-REELS.md     #     how to collect every reel link of a profile
└── config.example.sh             #     your @handle and Drive folder name
```

## Quick start

> Full step-by-step walkthrough: **[docs/SETUP.md](docs/SETUP.md)**

**Requirements:** macOS, Python 3.12+, `ffmpeg`, Google Drive for desktop, an Instagram **Business/Creator** account, a free GitHub account.

```bash
git clone https://github.com/<you>/reel-autopilot.git
cd reel-autopilot
cp config.example.sh config.sh        # then edit: MY_HANDLE, DRIVE_FOLDER_NAME
brew install ffmpeg
```

1. **Download:** double-click `reel-downloader/Open Reel Downloader.command`, paste links, then click **Download all**.
2. **Queue:** double-click `Upload Reels to Drive.command`.
3. **Automate:** fork/push this repo, then add in **Settings → Secrets and variables → Actions**:

   | Type | Name | Value |
   |---|---|---|
   | Secret | `IG_TOKEN` | long-lived Instagram / system-user access token |
   | Secret | `IG_USER_ID` | your Instagram account id (`17841…`) |
   | Secret | `GDRIVE_FOLDER_ID` | id of your Drive queue folder |
   | Variable | `GCP_WIF_PROVIDER` | `projects/…/locations/global/workloadIdentityPools/…/providers/…` |
   | Variable | `GCP_SERVICE_ACCOUNT` | `reel-poster@<project>.iam.gserviceaccount.com` |

4. **Test:** **Actions → Post next reel → Run workflow.** The run summary says ✅ Posted, ⏸ Paused or ⚠️ Retry next time.

## Daily workflow

```text
Paste links → Download all → Upload Reels to Drive → close the laptop ☕
```

The queue drains at 4 reels/day: 100 queued reels last 25 days. Watch the posts in the **Actions** tab (works from the GitHub mobile app too).

## Reliability: what happens when something goes wrong

| Situation | What the poster does |
|---|---|
| Network blip, Instagram 5xx, “try again later” | Retries the step after 15 s → 30 s → 60 s |
| Account temporarily unavailable / token problem / daily limit reached | **Pauses cleanly.** Nothing is touched, and the same reel is tried at the next slot |
| Instagram rejects a specific video | Marks one strike; on the second strike renames it `failed-N.*` so the queue moves on |
| Video codec Instagram dislikes (VP9, >60 fps…) | Converts to H.264/AAC and saves the fixed copy back to Drive |
| Cover is PNG/WebP/too big, or its link doesn't serve | Converts it to JPEG in Drive, checks the public link; if still unusable, falls back to the best frame |
| Direct upload refused from the runner | Falls back to a short-lived public Drive link, made private again right after |
| Run crashes after publishing | The file is already marked `posted=1`, so the next run only moves it. **No double posts** |
| Two runs at once | Prevented with a workflow `concurrency` group |

## Configuration

`config.sh` (copied from [`config.example.sh`](config.example.sh), never committed):

```bash
export MY_HANDLE="your.handle"          # replaces other pages' @handles in captions
export DRIVE_FOLDER_NAME="Reels Queue"  # folder inside "My Drive"
export DRIVE_ACCOUNT=""                 # optional: which Google account's Drive (email)
export IG_USER_ID=""                    # optional: for system-user tokens in Reel Planner
```

**Posting times:** edit the `cron` lines in [`.github/workflows/post-reel.yml`](.github/workflows/post-reel.yml). Times are UTC. IST = UTC + 5:30, so `30 4 * * *` = 10:00 IST.

## FAQ

<details>
<summary><b>Does my Mac need to stay on?</b></summary>

Only while downloading and while Google Drive uploads the files. Posting happens on GitHub's servers.
</details>

<details>
<summary><b>Why only ~12 reels when I paste a profile?</b></summary>

Logged-out visitors only see a profile's latest reels. To grab everything, collect all reel links with the one-line console script in **[docs/DOWNLOAD-ALL-REELS.md](docs/DOWNLOAD-ALL-REELS.md)** (also shown inside the app).
</details>

<details>
<summary><b>Why does a scheduled post sometimes go out 30–60 minutes late?</b></summary>

GitHub Actions queues scheduled jobs during busy periods. Every run still posts exactly one reel.
</details>

<details>
<summary><b>Can I post right now?</b></summary>

Yes: **Actions → Post next reel → Run workflow** (also from the GitHub app on your phone).
</details>

<details>
<summary><b>Is it safe for my account?</b></summary>

It uses only Meta's official Content Publishing API and stays far below the 50 posts/24 h limit. It never logs in to instagram.com or drives a browser there.
</details>

## Use responsibly

This tool downloads public content made by other people. **Only repost videos you have the rights or the creator's permission to use**, credit creators, and follow [Instagram's Terms of Use](https://help.instagram.com/581066165581870) and [Platform Terms](https://developers.facebook.com/terms/). Accounts that repost unlicensed content can be restricted by Instagram. You are responsible for how you use this project.

## License

[MIT](LICENSE) © Shreyash Mangale
