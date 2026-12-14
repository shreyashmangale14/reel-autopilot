"""Bulk Instagram reel downloader — paste links, get .mp4 files (+ caption .txt) in ./downloads.

No login: works for public reels only.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yt_dlp
from flask import Flask, Response, jsonify, request

BASE = Path(__file__).parent
DOWNLOADS = BASE / "downloads"
TMP = BASE / ".tmp"
PARALLEL = 3          # fewer at once = Instagram blocks fewer requests
RETRIES = 3           # extra tries per reel on connection problems
RETRY_WAIT = 20       # seconds; doubles each time (20, 40, 80)

app = Flask(__name__)
jobs, lock = {}, threading.Lock()
pool = ThreadPoolExecutor(max_workers=PARALLEL)


def set_job(jid, **kw):
    with lock:
        jobs[jid].update(kw)


def reel_code(link):
    m = re.search(r"instagram\.com/(?:[^/?#]+/)?(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", link)
    return m.group(1) if m else None


def profile_name(link):
    """'https://www.instagram.com/some.page?x=1', '@some.page' or 'some.page' -> 'some.page'."""
    m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", link)
    name = m.group(1) if m else link.strip().lstrip("@")
    if name in ("reel", "reels", "p", "tv", "explore", "stories") or not re.fullmatch(r"[A-Za-z0-9._]{1,30}", name):
        return None
    return name


_browser_lock = threading.Lock()


def list_profile_reels(username):
    """Open the public profile in a hidden, logged-out Chrome and read the reel links shown (about 12)."""
    from playwright.sync_api import sync_playwright
    with _browser_lock, sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_context(locale="en-US", viewport={"width": 1280, "height": 900}).new_page()
            page.goto(f"https://www.instagram.com/{username}/reels/", wait_until="domcontentloaded")
            try:
                page.wait_for_selector('a[href*="/reel/"]', timeout=20000)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1500)
            hrefs = page.eval_on_selector_all('a[href*="/reel/"]', "els => els.map(e => e.getAttribute('href'))")
        finally:
            browser.close()
    codes = list(dict.fromkeys(c for h in hrefs if (c := reel_code("https://www.instagram.com" + h))))
    return [f"https://www.instagram.com/reel/{c}/" for c in codes]


def add_job(link):
    jid = uuid.uuid4().hex[:8]
    with lock:
        jobs[jid] = {"link": link, "status": "queued", "result": "", "t": time.time()}
    pool.submit(download, jid, link)


def run_profile(jid, username):
    set_job(jid, status="reading profile")
    try:
        links = list_profile_reels(username)
        if not links:
            raise RuntimeError("no reels visible (private account, wrong name, or Instagram blocked the request)")
        existing = downloaded_codes()
        new = [l for l in links if reel_code(l) not in existing]
        for l in new:
            add_job(l)
        set_job(jid, status="done", result=f"found {len(links)} reels, {len(new)} new, {len(links) - len(new)} already downloaded")
    except Exception as e:  # noqa: BLE001
        set_job(jid, status="error", result=str(e)[:250])


HISTORY = BASE / "downloaded.json"   # every reel code ever downloaded (so renamed/deleted files aren't fetched again)
INDEX = BASE / "index.json"          # number -> {owner, code, link}
_name_lock = threading.Lock()


def downloaded_codes():
    return set(json.loads(HISTORY.read_text())) if HISTORY.exists() else set()


MY_HANDLE = os.environ.get("MY_HANDLE", "your.handle").lstrip("@").lower()  # set in config.sh
_MENTION = re.compile(r"(?<![\w.@])@([A-Za-z0-9._]*[A-Za-z0-9_])")
_BARE_HANDLE = re.compile(r"((?:credits?|edit(?:ed)?\s+by|edits?\s+by|ownership|owner|follow)\s*[:\-–—]?\s*)(?<![@\w.])([A-Za-z0-9._]{3,30})", re.I)
_PROMO_LINE = re.compile(r"follow|credit|ownership|owner|edit|\bby\b|\bdm\b|page", re.I)


def _looks_like_handle(w):
    """Instagram-style username: has . _ or a digit inside, has lowercase, isn't initials (C.S.) or a sentence end."""
    w2 = w.rstrip(".")
    return (w2.lower() != MY_HANDLE and len(w2) >= 3 and re.search(r"[._\d]", w2) is not None
            and re.search(r"[a-z]", w2) is not None and not re.fullmatch(r"(?:[A-Z]\.)+[A-Z]?", w))


def rewrite_caption(text, owner=""):
    """Replace the source page's @name (and @names on follow/credit lines) with @MY_HANDLE."""
    owner = (owner or "").lower()
    out = []
    for line in text.splitlines():
        promo = bool(_PROMO_LINE.search(line))
        line = _MENTION.sub(lambda m: "@" + MY_HANDLE if promo or m.group(1).lower() == owner else m.group(0), line)
        # usernames written without @ after "credit", "edit by", "ownership", "follow" (must look like a handle)
        line = _BARE_HANDLE.sub(lambda m: m.group(1) + "@" + MY_HANDLE
                                if _looks_like_handle(m.group(2)) else m.group(0), line)
        line = re.sub(r"(@" + re.escape(MY_HANDLE) + r")(?:[\s,&]+@" + re.escape(MY_HANDLE) + r")+", r"\1", line)
        out.append(line)
    return "\n".join(out)


def save_numbered(video, caption, owner, code, link, cover=None):
    """Save as the next free number: N.mp4 + N.txt, and remember the reel."""
    with _name_lock:
        DOWNLOADS.mkdir(exist_ok=True)
        nums = [int(p.stem) for p in DOWNLOADS.glob("*.mp4") if p.stem.isdigit()]
        index = json.loads(INDEX.read_text()) if INDEX.exists() else {}
        n = max(nums + [int(k) for k in index] + [0]) + 1
        shutil.move(str(video), DOWNLOADS / f"{n}.mp4")
        (DOWNLOADS / f"{n}.txt").write_text(caption, encoding="utf-8")
        if cover:
            shutil.move(str(cover), DOWNLOADS / f"{n}.jpg")  # original cover, used when posting
        index[str(n)] = {"owner": owner, "code": code, "link": link}
        INDEX.write_text(json.dumps(index, indent=1))
        HISTORY.write_text(json.dumps(sorted(downloaded_codes() | {code}), indent=1))
        return n


def _download_once(link, tmp):
    opts = {"quiet": True, "no_warnings": True, "noprogress": True,
            "outtmpl": str(tmp / "video.%(ext)s"),
            "format": "bv*[vcodec^=avc1]+ba[ext=m4a]/b[vcodec^=avc1]/bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",  # prefer H.264 (Instagram-ready)
            "merge_output_format": "mp4",
            "writethumbnail": True,   # the reel's original cover image
            # be gentle with Instagram and survive flaky connections
            "socket_timeout": 30, "retries": 5, "fragment_retries": 5, "extractor_retries": 3,
            "sleep_interval_requests": 1.5}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(link, download=True)


def _cover_to_jpg(tmp):
    """Find the downloaded cover (jpg/webp/png/heic) and convert it to a plain JPEG. Returns path or None."""
    src = next((p for p in tmp.glob("video.*") if p.suffix.lower() in (".jpg", ".jpeg", ".webp", ".png", ".heic")), None)
    if not src:
        return None
    out = tmp / "cover.jpg"
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-q:v", "2", str(out)])
    return out if r.returncode == 0 and out.exists() else None


def _is_temporary(msg):
    m = msg.lower()
    return any(w in m for w in ("httpsconnectionpool", "unable to download webpage", "error reading response",
                                "timed out", "timeout", "connection", "429", "too many", "rate", "temporarily",
                                "500", "502", "503", "504", "got error"))


def download(jid, link):
    tmp = TMP / uuid.uuid4().hex[:8]
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        wait = RETRY_WAIT
        for attempt in range(RETRIES + 1):
            set_job(jid, status="downloading", result="" if attempt == 0 else f"retry {attempt}/{RETRIES}")
            try:
                for old in tmp.glob("*"):
                    old.unlink(missing_ok=True)
                info = _download_once(link, tmp)
                break
            except Exception as e:  # noqa: BLE001
                msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
                if attempt == RETRIES or not _is_temporary(msg):
                    raise RuntimeError(msg)
                set_job(jid, status="downloading", result=f"connection problem, retrying in {wait}s ({attempt + 1}/{RETRIES})")
                time.sleep(wait)
                wait *= 2
        video = next((p for p in tmp.glob("video.*") if p.suffix in (".mp4", ".mkv", ".webm", ".mov")), None)
        if not video:
            raise RuntimeError("no video in this post (photo post?)")
        owner = re.sub(r"[^A-Za-z0-9._]", "", info.get("channel") or info.get("uploader_id") or "reel")
        code = reel_code(link) or info.get("id")
        cover = _cover_to_jpg(tmp)
        n = save_numbered(video, rewrite_caption((info.get("description") or "").strip(), owner), owner, code, link, cover)
        set_job(jid, status="done", result=f"{n}.mp4 (from @{owner})" + (" + cover" if cover else " (no cover found)"))
    except Exception as e:  # noqa: BLE001
        set_job(jid, status="error", result=str(e)[:250])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@app.post("/api/download")
def api_download():
    text = (request.json or {}).get("links", "")
    existing = downloaded_codes()
    queued, skipped, profiles, rejected = 0, 0, 0, []
    for line in dict.fromkeys(l.strip() for l in text.splitlines() if l.strip()):
        code = reel_code(line)
        if code:  # a single reel
            if code in existing:
                skipped += 1
                continue
            existing.add(code)
            add_job(line)
            queued += 1
            continue
        name = profile_name(line)
        if not name:
            rejected.append(line)
            continue
        jid = uuid.uuid4().hex[:8]  # a profile: list its reels, then queue them
        with lock:
            jobs[jid] = {"link": f"https://www.instagram.com/{name}/", "status": "queued", "result": "", "t": time.time()}
        pool.submit(run_profile, jid, name)
        profiles += 1
    return jsonify(queued=queued, skipped=skipped, profiles=profiles, rejected=rejected)


@app.get("/api/jobs")
def api_jobs():
    with lock:
        return jsonify(sorted(jobs.values(), key=lambda j: -j["t"]))


@app.post("/api/open")
def api_open():
    DOWNLOADS.mkdir(exist_ok=True)
    subprocess.run(["open", str(DOWNLOADS)], check=False)
    return jsonify(ok=True)


@app.post("/api/retry-failed")
def api_retry_failed():
    """Put every failed download back in the queue."""
    with lock:
        failed = [(k, v["link"]) for k, v in jobs.items() if v["status"] == "error" and "/reel/" in v["link"]]
        for k, _ in failed:
            del jobs[k]
    for _, link in failed:
        add_job(link)
    return jsonify(retried=len(failed))


@app.post("/api/clear")
def api_clear():
    with lock:
        for k in [k for k, v in jobs.items() if v["status"] in ("done", "error")]:
            del jobs[k]
    return jsonify(ok=True)


@app.get("/api/stats")
def api_stats():
    nums = [int(p.stem) for p in DOWNLOADS.glob("*.mp4") if p.stem.isdigit()] if DOWNLOADS.exists() else []
    index = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    used = nums + [int(k) for k in index]
    size = sum(p.stat().st_size for p in DOWNLOADS.glob("*.mp4")) if DOWNLOADS.exists() else 0
    return jsonify(in_folder=len(nums), next_number=max(used + [0]) + 1, total=len(downloaded_codes()),
                   size_mb=round(size / 1e6), handle=MY_HANDLE)


PAGE_FILE = BASE / "page.html"


@app.get("/")
def index():
    return Response(PAGE_FILE.read_text(encoding="utf-8"), mimetype="text/html")


if __name__ == "__main__":
    print("Open http://127.0.0.1:8765")
    app.run(host="127.0.0.1", port=8765, threaded=True)
