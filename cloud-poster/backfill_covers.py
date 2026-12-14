"""One-time helper: fetch the ORIGINAL cover image for reels already in Google Drive.

For every N.mp4 in your Google Drive reels folder that has no N.jpg yet, look up its
original Instagram link in reel-downloader/index.json, download only the cover image
(no video), and save it as N.jpg in the same Drive folder (through the Google Drive app).

Run:  source ../config.sh && python3 backfill_covers.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yt_dlp

BASE = Path(__file__).resolve().parent.parent
INDEX = BASE / "reel-downloader" / "index.json"
FOLDER = os.environ.get("DRIVE_FOLDER_NAME", "Reels Queue")  # set in config.sh
DRIVE = next((d / "My Drive" / FOLDER for d in sorted((Path.home() / "Library/CloudStorage").glob("GoogleDrive-*"))
              if (d / "My Drive" / FOLDER).is_dir()), Path.home() / "Library/CloudStorage/GoogleDrive/My Drive" / FOLDER)


def fetch_cover(link, out_jpg):
    with tempfile.TemporaryDirectory() as tmp:
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "writethumbnail": True,
                "outtmpl": str(Path(tmp) / "cover.%(ext)s"), "socket_timeout": 30, "extractor_retries": 3}
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(link, download=True)
        src = next((p for p in Path(tmp).glob("cover.*")), None)
        if not src:
            raise RuntimeError("no cover image")
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-q:v", "2", str(out_jpg)])
        if r.returncode != 0:
            raise RuntimeError("couldn't convert cover")


def main():
    if not DRIVE.is_dir():
        sys.exit(f"Google Drive folder not found: {DRIVE}")
    index = json.loads(INDEX.read_text())
    todo = sorted((int(p.stem) for p in DRIVE.glob("*.mp4") if p.stem.isdigit() and not (DRIVE / f"{p.stem}.jpg").exists()))
    print(f"{len(todo)} reel(s) need a cover", flush=True)
    ok = fail = 0
    for n in todo:
        link = (index.get(str(n)) or {}).get("link")
        if not link:
            print(f"{n}: no original link known, skipped (the poster will pick the best frame)", flush=True)
            fail += 1
            continue
        wait = 20
        for attempt in range(4):
            try:
                fetch_cover(link, DRIVE / f"{n}.jpg")
                ok += 1
                print(f"{n}: cover saved", flush=True)
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 3:
                    fail += 1
                    print(f"{n}: failed ({str(e)[:80]}); the poster will pick the best frame", flush=True)
                else:
                    time.sleep(wait)
                    wait *= 2
        time.sleep(2)  # be gentle with Instagram
    print(f"Done: {ok} covers saved, {fail} without (they get the best frame automatically).", flush=True)


if __name__ == "__main__":
    main()
