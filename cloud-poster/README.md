# cloud-poster

Runs on GitHub Actions ([`../.github/workflows/post-reel.yml`](../.github/workflows/post-reel.yml)). Each run posts **one** reel:

1. Lists the Drive queue folder and archives anything already marked `posted=1`.
2. Health-checks Instagram (account reachable, daily publishing limit). If it fails, the run pauses and changes nothing.
3. Takes the lowest `N.mp4` with its `N.txt` caption and `N.jpg` cover.
4. Converts the video to H.264/AAC if Instagram wouldn't accept it.
5. Validates the cover (re-encodes to JPEG if needed), shares it briefly and checks the public link.
6. Creates the Reel container (direct upload, falling back to a temporary public Drive link) and publishes.
7. Marks the file `posted=1`, then moves the three files to `Posted/`.

Errors: temporary ones are retried with back-off; account problems pause the run; a reel rejected twice becomes `failed-N.*`.

`backfill_covers.py` is a one-off helper: it fetches the original cover for every `N.mp4` already in your Drive folder that has no `N.jpg`, using `reel-downloader/index.json`.

Run locally (with a service-account key instead of keyless auth):

```bash
pip install -r requirements.txt
export IG_TOKEN=... IG_USER_ID=... GDRIVE_FOLDER_ID=... GDRIVE_SA_JSON="$(cat key.json)"
python post.py
```
