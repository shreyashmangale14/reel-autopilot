# Setup guide

About 45 minutes, one time. You need: a Mac, an Instagram **Business or Creator** account, a Facebook account (to own the Meta developer app), a Google account and a GitHub account.

- [1. Local apps](#1-local-apps)
- [2. Google Drive queue folder](#2-google-drive-queue-folder)
- [3. Instagram API access (Meta)](#3-instagram-api-access-meta)
- [4. Google Cloud: let GitHub read your Drive folder (keyless)](#4-google-cloud-let-github-read-your-drive-folder-keyless)
- [5. GitHub: secrets, variables and first run](#5-github-secrets-variables-and-first-run)
- [Troubleshooting](#troubleshooting)

---

## 1. Local apps

```bash
brew install ffmpeg python@3.12
git clone https://github.com/<you>/reel-autopilot.git && cd reel-autopilot
cp config.example.sh config.sh && open -e config.sh   # set MY_HANDLE and DRIVE_FOLDER_NAME
```

Double-click **`reel-downloader/Open Reel Downloader.command`**. The first run installs `flask`, `yt-dlp` and `playwright`, then opens `http://127.0.0.1:8765`.

> macOS may block a downloaded `.command` file the first time: right-click it → **Open** → **Open**.

## 2. Google Drive queue folder

1. Install **[Google Drive for desktop](https://www.google.com/drive/download/)** and sign in.
2. In Drive's **Preferences → Google Drive**, choose **Stream files** (files live in the cloud, so your disk stays free).
3. Turn **off** “Back up” for Desktop/Documents/Downloads unless you want those uploaded too.
4. Create the folder `My Drive/Reels Queue` (or the name you set in `config.sh`).
5. Copy the folder id from its URL: `https://drive.google.com/drive/folders/<FOLDER_ID>`.

Now **`Upload Reels to Drive.command`** moves `N.mp4 / N.txt / N.jpg` from `reel-downloader/downloads` into that folder. Captions and covers go first, so the cloud never sees a video without them. After each file finishes uploading, the script removes the Mac copy.

## 3. Instagram API access (Meta)

1. Convert your Instagram to a **Professional (Business or Creator)** account and link it to a **Facebook Page**.
2. Go to **[developers.facebook.com](https://developers.facebook.com/apps)** → *Create app* → use case **“Manage messaging & content on Instagram”** (Instagram API with Facebook Login).
3. Add permissions: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`.
4. Get a **long-lived token**. The most robust option is a **system user** token, which never expires:
   - [business.facebook.com](https://business.facebook.com) → *Settings → Users → System users* → *Add* (Admin).
   - *Assign assets*: your app (full control) and your Instagram account / Page.
   - *Generate new token* → pick your app → expiry **Never** → tick the permissions above.
5. Find your Instagram account id (`17841…`):

   ```bash
   curl -s "https://graph.facebook.com/v27.0/me/accounts?fields=instagram_business_account{id,username}&access_token=$TOKEN"
   ```

> Keep the token secret: it goes only into GitHub **Secrets** (and, if you use Reel Planner, into its local `data.json`, which is git-ignored).

## 4. Google Cloud: let GitHub read your Drive folder (keyless)

GitHub proves its identity to Google with **Workload Identity Federation**, so there is no JSON key to store or leak.

```bash
PROJECT=reel-autopilot-$RANDOM
REPO=<github-user>/<repo-name>

gcloud projects create $PROJECT && gcloud config set project $PROJECT
gcloud services enable drive.googleapis.com iamcredentials.googleapis.com sts.googleapis.com

# the identity that will read/move files in your Drive folder
gcloud iam service-accounts create reel-poster --display-name "Reel poster"
SA=reel-poster@$PROJECT.iam.gserviceaccount.com

# trust GitHub Actions runs from *your* repository only
gcloud iam workload-identity-pools create github --location=global
gcloud iam workload-identity-pools providers create-oidc gh-repo --location=global \
  --workload-identity-pool=github --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition="assertion.repository=='$REPO'"

NUM=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
gcloud iam service-accounts add-iam-policy-binding $SA --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$NUM/locations/global/workloadIdentityPools/github/attribute.repository/$REPO"

echo "GCP_WIF_PROVIDER = projects/$NUM/locations/global/workloadIdentityPools/github/providers/gh-repo"
echo "GCP_SERVICE_ACCOUNT = $SA"
```

Finally, open your Drive queue folder → **Share** → add the service account email as **Editor**.

## 5. GitHub: secrets, variables and first run

In your repository: **Settings → Secrets and variables → Actions**.

| Tab | Name | Value |
|---|---|---|
| Secrets | `IG_TOKEN` | the token from step 3 |
| Secrets | `IG_USER_ID` | your `17841…` id |
| Secrets | `GDRIVE_FOLDER_ID` | folder id from step 2 |
| Variables | `GCP_WIF_PROVIDER` | printed at the end of step 4 |
| Variables | `GCP_SERVICE_ACCOUNT` | printed at the end of step 4 |

The workflow stays idle until `GCP_WIF_PROVIDER` is set, so forks don't spam failed runs.

**First run:** *Actions → Post next reel → Run workflow.* Open the run to see the summary:

| Summary | Meaning |
|---|---|
| ✅ Posted reel N | Done; files moved to `Posted/` |
| ⏸ Paused this time | Instagram unavailable / limit reached; nothing changed, retried next slot |
| ⚠️ Reel N rejected once | Will be retried next slot; skipped after a second rejection |
| Drive connected ✓, no reels waiting | Queue is empty |

**Schedule:** edit the four `cron` lines in `.github/workflows/post-reel.yml` (UTC).

## Troubleshooting

| Problem | Fix |
|---|---|
| `Open Reel Downloader.command` closes instantly | Install Python 3.12+ from python.org; Homebrew's newest Python may refuse `pip install` (PEP 668) |
| Many downloads fail with connection errors | Instagram rate-limits; wait a few minutes and click **Retry failed** |
| Upload window says “still uploading” for long | Large batches take time; you can close it, since uploads continue and the next run frees the rest |
| Run fails at “Sign in to Google” | Check both repository **variables** and that the provider's `attribute-condition` matches `owner/repo` exactly |
| `Application does not have permission` | The token is missing `instagram_content_publish`, or the system user isn't assigned to the Instagram account |
| Post appears with a random frame as cover | `N.jpg` wasn't in Drive yet when that reel posted; keep Google Drive running until uploads finish |
