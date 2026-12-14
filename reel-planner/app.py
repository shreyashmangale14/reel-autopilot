"""Reel Planner — your own reel scheduler for Instagram (no Instagram login, no Meta, no Buffer).

- Import reels from ../reel-downloader/downloads (N.mp4 + N.txt caption) into ./reels
- Set posting times (e.g. 10:00, 15:00, 20:00) -> that's your posts per day
- At each time: a notification + this page opens with the reel that's due
- Click "Post now": caption is copied, the video is shown in Finder, Instagram opens.
  You drag the video in, paste, Share. Then click "Posted": the reel is deleted and logged.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from flask import Flask, Response, abort, jsonify, request, send_file

BASE = Path(__file__).parent
REELS = BASE / "reels"
DATA = BASE / "data.json"
SOURCE = BASE.parent / "reel-downloader" / "downloads"
PORT = 8770
MY_HANDLE = os.environ.get("MY_HANDLE", "your.handle").lstrip("@").lower()  # set in config.sh
KNOWN_IG_ID = os.environ.get("IG_USER_ID", "")  # optional: your Instagram account id (for system-user tokens)

app = Flask(__name__)
lock = threading.RLock()


# ---------------- data ----------------
def load():
    if DATA.exists():
        return json.loads(DATA.read_text())
    return {"times": ["10:00", "15:00", "20:00"], "paused": False, "next_slot": None,
            "queue": [], "history": [], "notified_slot": None}


def save(d):
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False))
    tmp.replace(DATA)


def caption_of(rid):
    f = REELS / f"{rid}.txt"
    return f.read_text(encoding="utf-8") if f.exists() else ""


# ---------------- schedule ----------------
def slots_after(times, start, count):
    """The next `count` posting times strictly after `start`."""
    out, day = [], start.date()
    times = sorted(times)
    while len(out) < count and times:
        for t in times:
            h, m = map(int, t.split(":"))
            dt = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)
            if dt > start:
                out.append(dt)
                if len(out) == count:
                    break
        day += timedelta(days=1)
    return out


def next_slot_after(times, start):
    s = slots_after(times, start, 1)
    return s[0] if s else None


def plan(d, now=None):
    """Projected time for every reel in the queue. The first one can be due (time already passed)."""
    now = now or datetime.now()
    if not d["queue"] or not d["times"]:
        return []
    first = datetime.fromisoformat(d["next_slot"]) if d["next_slot"] else next_slot_after(d["times"], now)
    rest = slots_after(d["times"], max(first, now), len(d["queue"]) - 1)
    return [first] + rest


def is_due(d, now=None):
    now = now or datetime.now()
    return bool(d["queue"]) and not d["paused"] and d["next_slot"] and datetime.fromisoformat(d["next_slot"]) <= now


def advance(d):
    """After a post (or skip), the next reel goes to the next posting time from now (no pile-up of missed slots)."""
    nxt = next_slot_after(d["times"], datetime.now())
    d["next_slot"] = nxt.isoformat() if nxt else None


# ---------------- Instagram (official API, Instagram Login) ----------------
IG_GRAPH = "https://graph.instagram.com/v27.0"   # token from "Instagram login"
FB_GRAPH = "https://graph.facebook.com/v27.0"    # token from "Unified / Facebook login" (incl. system-user tokens)


def _base(ig):
    return FB_GRAPH if ig.get("api") == "facebook" else IG_GRAPH


def ig_get(path, token, base=IG_GRAPH, **params):
    r = requests.get(f"{base}/{path}", params={**params, "access_token": token}, timeout=60)
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"].get("message", "Instagram error"))
    return data


def ig_post(path, token, base=IG_GRAPH, **data):
    r = requests.post(f"{base}/{path}", data={**data, "access_token": token}, timeout=120)
    out = r.json()
    if "error" in out:
        raise RuntimeError(out["error"].get("message", "Instagram error"))
    return out


def connect_token(token):
    """Works with both token types; finds your account automatically."""
    token = re.sub(r"\s+", "", token).strip("'\"")
    if not token:
        raise RuntimeError("the token box was empty")
    try:  # Instagram-login token
        me = ig_get("me", token, IG_GRAPH, fields="user_id,username,account_type")
        me = me["data"][0] if "data" in me else me
        return {"api": "instagram", "token": token, "user_id": str(me["user_id"]), "username": me["username"],
                "account_type": me.get("account_type", ""), "token_time": time.time()}
    except Exception as e:  # noqa: BLE001
        first_err = str(e)
    accounts, fb_err = [], ""
    try:  # Facebook / Unified-login token: is it valid at all?
        ig_get("me", token, FB_GRAPH, fields="id,name")
    except Exception as e:  # noqa: BLE001
        fb_err = str(e)
    try:  # Instagram accounts linked to Pages
        pages = ig_get("me/accounts", token, FB_GRAPH, fields="instagram_business_account{id,username}").get("data", [])
        accounts += [p["instagram_business_account"] for p in pages if p.get("instagram_business_account")]
    except Exception:  # noqa: BLE001
        pass
    try:  # Instagram accounts owned by the business portfolio
        biz = ig_get("me/businesses", token, FB_GRAPH, fields="owned_instagram_accounts{id,username},instagram_accounts{id,username}").get("data", [])
        for b in biz:
            for key in ("owned_instagram_accounts", "instagram_accounts"):
                accounts += (b.get(key) or {}).get("data", [])
    except Exception:  # noqa: BLE001
        pass
    if not accounts and KNOWN_IG_ID:  # system-user tokens: ask for the known account directly
        try:
            a = ig_get(KNOWN_IG_ID, token, FB_GRAPH, fields="id,username")
            accounts.append(a)
        except Exception as e:  # noqa: BLE001
            fb_err = fb_err or str(e)
    if not accounts:
        looks = ("starts with EAA (Facebook token)" if token.startswith("EAA") else
                 "starts with IG (Instagram token)" if token.startswith("IG") else
                 f"starts with '{token[:3]}…', {len(token)} characters: this may not be an access token")
        raise RuntimeError(f"token not accepted. Pasted text {looks}. "
                           f"Instagram said: {first_err[:90]} | Facebook said: {fb_err[:90]}")
    acc = next((a for a in accounts if a.get("username", "").lower() == MY_HANDLE), accounts[0])
    return {"api": "facebook", "token": token, "user_id": str(acc["id"]), "username": acc.get("username", "?"),
            "account_type": "business", "token_time": time.time()}


def refresh_token_if_old(d):
    """Long-lived tokens last 60 days; renew weekly so it never expires while the app is used."""
    ig = d.get("ig")
    if not ig or ig.get("api") == "facebook" or time.time() - ig.get("token_time", 0) < 7 * 86400:
        return
    r = requests.get("https://graph.instagram.com/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": ig["token"]}, timeout=60).json()
    if "access_token" in r:
        ig["token"], ig["token_time"] = r["access_token"], time.time()


def clean_caption(text):
    """Instagram limits: 2200 characters, 30 hashtags."""
    seen = 0

    def keep(m):
        nonlocal seen
        seen += 1
        return m.group(0) if seen <= 30 else ""
    text = re.sub(r"#\w+", keep, text)
    return text.strip()[:2200]


def _wait_finished(container, token, log, base=IG_GRAPH):
    for _ in range(60):  # up to ~10 minutes
        s = ig_get(container, token, base, fields="status_code,status")
        code = s.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram couldn't process the video: {s.get('status', code)}")
        log("Instagram is processing the video…")
        time.sleep(10)
    raise RuntimeError("Instagram took too long to process the video")


def _temp_public_url(video):  # also used for cover images
    """Upload to a free 1-hour temporary host so Instagram can fetch the file (documented route)."""
    with open(video, "rb") as f:
        r = requests.post("https://litterbox.catbox.moe/resources/internals/api.php",
                          data={"reqtype": "fileupload", "time": "1h"},
                          files={"fileToUpload": (video.name, f, "video/mp4")}, timeout=600)
    url = r.text.strip()
    if not url.startswith("https://"):
        raise RuntimeError(f"temporary upload failed: {url[:120]}")
    return url


def _probe(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate",
                          "-of", "json", str(video)], capture_output=True, text=True).stdout
    return json.loads(out or "{}").get("streams", [])


def prepare_video(video, log):
    """Instagram Reels need H.264/HEVC video, AAC audio (<=48kHz), <=1920px wide, 23-60 fps.
    If the file doesn't match, convert it (same shape) to a temporary H.264/AAC copy."""
    streams = _probe(video)
    v = next((x for x in streams if x.get("codec_type") == "video"), {})
    a = next((x for x in streams if x.get("codec_type") == "audio"), None)
    try:
        num, den = (v.get("r_frame_rate") or "30/1").split("/")
        fps = float(num) / float(den or 1)
    except Exception:  # noqa: BLE001
        fps = 30.0
    ok = (v.get("codec_name") in ("h264", "hevc") and int(v.get("width") or 0) <= 1920
          and 23 <= fps <= 60 and (a is None or (a.get("codec_name") == "aac" and int(a.get("sample_rate") or 0) <= 48000)))
    if ok:
        return video, None
    log(f"converting video ({v.get('codec_name')}) to an Instagram-friendly format…")
    tmp = WORK_DIR / f"{video.stem}-ig.mp4"
    WORK_DIR.mkdir(exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
           "-vf", "scale='min(1920,iw)':-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-movflags", "+faststart"]
    if fps > 60:
        cmd += ["-r", "60"]
    elif fps < 23:
        cmd += ["-r", "30"]
    subprocess.run(cmd + [str(tmp)], check=True)
    return tmp, tmp


def publish_reel(rid, ig, log=print):
    """Post reels/<rid>.mp4 with its caption. Returns the post link."""
    original = REELS / f"{rid}.mp4"
    video, tmp = prepare_video(original, log)
    try:
        return _publish(rid, video, ig, log)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def _cover_params(rid, log):
    jpg = REELS / f"{rid}.jpg"
    if not jpg.exists():
        return {}
    try:
        url = _temp_public_url(jpg)  # 1-hour link so Instagram can read the cover
        log("using the original cover")
        return {"cover_url": url}
    except Exception as e:  # noqa: BLE001
        log(f"cover skipped ({str(e)[:60]})")
        return {}


def _publish(rid, video, ig, log):
    token, uid, base = ig["token"], ig["user_id"], _base(ig)
    cover = _cover_params(rid, log)
    caption = clean_caption(caption_of(rid))
    container = None
    try:  # 1) direct upload from this Mac
        log("uploading from this Mac…")
        c = ig_post(f"{uid}/media", token, base, media_type="REELS", upload_type="resumable",
                    caption=caption, share_to_feed="true", **cover)
        with open(video, "rb") as f:
            r = requests.post(c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v27.0/{c['id']}",
                              headers={"Authorization": f"OAuth {token}", "offset": "0",
                                       "file_size": str(video.stat().st_size)}, data=f, timeout=900)
        if r.status_code != 200 or '"success":true' not in r.text.replace(" ", ""):
            raise RuntimeError(r.text[:150])
        container = c["id"]
        _wait_finished(container, token, log, base)
    except Exception as e:  # noqa: BLE001
        direct_err = str(e)[:150]
        log(f"direct upload failed ({direct_err[:80]}); trying a 1-hour temporary link…")
        try:
            url = _temp_public_url(video)
        except Exception as e2:  # noqa: BLE001
            raise RuntimeError(f"direct upload failed: {direct_err} | temporary link also failed: {str(e2)[:60]}")
        container = ig_post(f"{uid}/media", token, base, media_type="REELS", video_url=url,
                            caption=caption, share_to_feed="true", **cover)["id"]
        _wait_finished(container, token, log, base)
    log("publishing…")
    media_id = ig_post(f"{uid}/media_publish", token, base, creation_id=container)["id"]
    try:
        return ig_get(media_id, token, base, fields="permalink").get("permalink") or media_id
    except Exception:  # noqa: BLE001
        return media_id


_posting = threading.Lock()
status_line = {"text": ""}


def auto_post_first():
    """Post the first reel in the queue now. Used at posting times (auto mode) and by the button."""
    if not _posting.acquire(blocking=False):
        return
    try:
        with lock:
            d = load()
            if not d["queue"] or not d.get("ig"):
                return
            refresh_token_if_old(d)
            save(d)
            rid, ig = d["queue"][0], dict(d["ig"])
        status_line["text"] = f"Posting reel {rid}…"
        try:
            link = publish_reel(rid, ig, log=lambda s: status_line.update(text=f"Reel {rid}: {s}"))
            with lock:
                d = load()
                if rid in d["queue"]:
                    d["queue"].remove(rid)
                _trash(rid)
                d["history"].append({"id": rid, "action": "posted", "link": link,
                                     "at": datetime.now().strftime("%d %b %H:%M")})
                advance(d)
                if not d["queue"]:
                    d["next_slot"] = None
                save(d)
            status_line["text"] = f"Reel {rid} posted ✓"
            notify("Reel Planner", f"Reel {rid} posted to Instagram ✓")
        except Exception as e:  # noqa: BLE001
            with lock:
                d = load()
                d["history"].append({"id": rid, "action": "failed", "error": str(e)[:300],
                                     "at": datetime.now().strftime("%d %b %H:%M")})
                fails = sum(1 for h in d["history"][-3:] if h["id"] == rid and h["action"] == "failed")
                if fails >= 2 and rid in d["queue"]:  # failed twice: move it to the end, try others
                    d["queue"].append(d["queue"].pop(d["queue"].index(rid)))
                advance(d)  # try again at the next posting time
                save(d)
            status_line["text"] = f"Reel {rid} failed: {str(e)[:150]}"
            notify("Reel Planner", f"Reel {rid} could not be posted. Open the planner for details.")
    finally:
        _posting.release()


# ---------------- background: alert when a reel is due ----------------
def notify(title, text):
    safe = lambda s: s.replace("\\", "").replace('"', "'")  # noqa: E731
    subprocess.run(["osascript", "-e", f'display notification "{safe(text)}" with title "{safe(title)}" sound name "Glass"'],
                   check=False)


def watcher():
    while True:
        try:
            with lock:
                d = load()
                due = is_due(d) and d.get("notified_slot") != d["next_slot"]
                if due:
                    d["notified_slot"] = d["next_slot"]
                    save(d)
            if due:
                if d.get("auto_post") and d.get("ig"):
                    auto_post_first()  # posts by itself through the official API
                else:
                    notify("Reel Planner", f"Time to post reel {d['queue'][0]}. Opening the planner…")
                    subprocess.run(["open", f"http://127.0.0.1:{PORT}/#due"], check=False)
        except Exception as e:  # noqa: BLE001
            print("watcher:", e)
        time.sleep(20)


# ---------------- API ----------------
def state():
    d = load()
    times = plan(d)
    due = is_due(d)
    items = []
    for i, rid in enumerate(d["queue"]):
        t = times[i] if i < len(times) else None
        items.append({"id": rid, "caption": caption_of(rid),
                      "when": t.strftime("%a %d %b · %H:%M") if t else "-",
                      "iso": t.isoformat() if t else None, "due": due and i == 0})
    src = sorted(SOURCE.glob("*.mp4"), key=lambda p: (len(p.stem), p.stem)) if SOURCE.exists() else []
    posted = [h for h in d["history"] if h.get("action") == "posted"]
    today = datetime.now().strftime("%d %b")
    week_ago = datetime.now() - timedelta(days=7)

    def _dt(h):
        try:
            return datetime.strptime(f"{datetime.now().year} {h['at']}", "%Y %d %b %H:%M")
        except Exception:  # noqa: BLE001
            return datetime.min
    return {"times": d["times"], "paused": d["paused"], "queue": items, "due": due,
            "history": list(reversed(d["history"]))[:80], "available": len(src),
            "per_day": len(d["times"]), "last_day": times[-1].strftime("%a %d %b") if times else "-",
            "days_left": round(len(items) / max(1, len(d["times"])), 1),
            "posted_today": sum(1 for h in posted if h["at"].startswith(today)),
            "posted_week": sum(1 for h in posted if _dt(h) >= week_ago),
            "posted_total": len(posted), "handle": MY_HANDLE,
            "ig": ({"username": d["ig"]["username"], "account_type": d["ig"].get("account_type", "")} if d.get("ig") else None),
            "auto_post": bool(d.get("auto_post")), "status": status_line["text"],
            "posting": _posting.locked(), "now": datetime.now().isoformat()}


@app.get("/api/state")
def api_state():
    with lock:
        return jsonify(state())


@app.post("/api/import")
def api_import():
    """Move N reels (N.mp4 + N.txt) from the downloader's folder into the planner queue, lowest numbers first."""
    n = max(1, min(1000, int((request.json or {}).get("count") or 1)))
    with lock:
        d = load()
        REELS.mkdir(exist_ok=True)
        files = sorted(SOURCE.glob("*.mp4"), key=lambda p: (len(p.stem), p.stem)) if SOURCE.exists() else []
        moved = 0
        for mp4 in files[:n]:
            rid = mp4.stem
            if (REELS / f"{rid}.mp4").exists() or rid in d["queue"]:
                continue
            shutil.move(str(mp4), REELS / f"{rid}.mp4")
            jpg = mp4.with_suffix(".jpg")
            if jpg.exists():
                shutil.move(str(jpg), REELS / f"{rid}.jpg")  # original cover
            txt = mp4.with_suffix(".txt")
            if txt.exists():
                shutil.move(str(txt), REELS / f"{rid}.txt")
            else:
                (REELS / f"{rid}.txt").write_text("", encoding="utf-8")
            d["queue"].append(rid)
            moved += 1
        if moved and not d["next_slot"]:
            advance(d)
        save(d)
    return jsonify(imported=moved)


@app.post("/api/settings")
def api_settings():
    body = request.json or {}
    with lock:
        d = load()
        if "times" in body:
            clean = set()
            for t in body["times"]:
                m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", t)
                if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
                    clean.add(f"{int(m.group(1)):02d}:{m.group(2)}")
            if not clean:
                return jsonify(error="Enter at least one time like 10:00"), 400
            d["times"] = sorted(clean)
            advance(d)  # re-plan from now with the new times
        if "paused" in body:
            d["paused"] = bool(body["paused"])
            if not d["paused"]:
                advance(d)
        save(d)
    return jsonify(ok=True)


@app.post("/api/caption")
def api_caption():
    body = request.json or {}
    rid = str(body.get("id", ""))
    with lock:
        if rid not in load()["queue"]:
            abort(404)
        (REELS / f"{rid}.txt").write_text(body.get("caption", ""), encoding="utf-8")
    return jsonify(ok=True)


@app.post("/api/move")
def api_move():
    body = request.json or {}
    rid, where = str(body.get("id", "")), body.get("where")
    with lock:
        d = load()
        q = d["queue"]
        if rid not in q:
            abort(404)
        i = q.index(rid)
        q.pop(i)
        j = {"up": max(0, i - 1), "down": min(len(q), i + 1), "top": 0, "bottom": len(q)}.get(where, i)
        q.insert(j, rid)
        save(d)
    return jsonify(ok=True)


def _trash(rid):
    """Move a reel's files to the macOS Trash (recoverable)."""
    trash = Path.home() / ".Trash"
    for ext in (".mp4", ".txt", ".jpg"):
        f = REELS / f"{rid}{ext}"
        if f.exists():
            dest = trash / f"reel-planner {rid}{ext}"
            if dest.exists():
                dest = trash / f"reel-planner {rid} {int(time.time())}{ext}"
            shutil.move(str(f), dest)


@app.post("/api/remove")
def api_remove():
    rid = str((request.json or {}).get("id", ""))
    with lock:
        d = load()
        if rid not in d["queue"]:
            abort(404)
        was_first = d["queue"][0] == rid
        d["queue"].remove(rid)
        _trash(rid)
        d["history"].append({"id": rid, "action": "removed", "at": datetime.now().strftime("%d %b %H:%M")})
        if not d["queue"]:
            d["next_slot"] = None
        elif was_first and is_due(d):
            advance(d)  # removed the reel that was due: next one waits for the next time
        save(d)
    return jsonify(ok=True)


@app.post("/api/post-now")
def api_post_now():
    """Help you post: copy caption, show the video in Finder, open Instagram."""
    rid = str((request.json or {}).get("id", ""))
    with lock:
        if rid not in load()["queue"]:
            abort(404)
    subprocess.run(["pbcopy"], input=caption_of(rid).encode("utf-8"), check=False)
    subprocess.run(["open", "-R", str(REELS / f"{rid}.mp4")], check=False)
    subprocess.run(["open", "https://www.instagram.com/"], check=False)
    return jsonify(ok=True)


@app.post("/api/copy")
def api_copy():
    rid = str((request.json or {}).get("id", ""))
    subprocess.run(["pbcopy"], input=caption_of(rid).encode("utf-8"), check=False)
    return jsonify(ok=True)


@app.post("/api/posted")
def api_posted():
    """You posted the first reel: delete it, log it, move on to the next time slot."""
    rid = str((request.json or {}).get("id", ""))
    with lock:
        d = load()
        if rid not in d["queue"]:
            abort(404)
        first = d["queue"][0] == rid
        d["queue"].remove(rid)
        _trash(rid)
        d["history"].append({"id": rid, "action": "posted", "at": datetime.now().strftime("%d %b %H:%M")})
        if first:
            advance(d)
        if not d["queue"]:
            d["next_slot"] = None
        save(d)
    return jsonify(ok=True)


@app.post("/api/skip")
def api_skip():
    """Not now: move the due reel to the end of the queue and wait for the next time."""
    with lock:
        d = load()
        if d["queue"]:
            d["queue"].append(d["queue"].pop(0))
            advance(d)
            save(d)
    return jsonify(ok=True)


@app.post("/api/connect")
def api_connect():
    try:
        ig = connect_token((request.json or {}).get("token", ""))
    except Exception as e:  # noqa: BLE001
        status_line["text"] = f"Connect failed: {str(e)[:300]}"
        print("connect failed:", str(e)[:300])
        return jsonify(error=f"Could not connect: {e}"), 400
    with lock:
        d = load()
        d["ig"] = ig
        save(d)
    return jsonify(ok=True, username=ig["username"], right=ig["username"].lower() == MY_HANDLE)


@app.post("/api/disconnect")
def api_disconnect():
    with lock:
        d = load()
        d.pop("ig", None)
        d["auto_post"] = False
        save(d)
    return jsonify(ok=True)


@app.post("/api/auto")
def api_auto():
    with lock:
        d = load()
        if not d.get("ig"):
            return jsonify(error="Connect Instagram first"), 400
        d["auto_post"] = bool((request.json or {}).get("on"))
        save(d)
    return jsonify(ok=True)


@app.post("/api/post-auto")
def api_post_auto():
    """Post the first reel through the API right now."""
    rid = str((request.json or {}).get("id") or "")
    with lock:
        d = load()
        if not d.get("ig"):
            return jsonify(error="Connect Instagram first"), 400
        if _posting.locked():
            return jsonify(error="A reel is already being posted"), 409
        if rid and rid in d["queue"]:  # post this one now: move it to the front
            d["queue"].remove(rid)
            d["queue"].insert(0, rid)
            save(d)
    threading.Thread(target=auto_post_first, daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/reorder")
def api_reorder():
    """Drag and drop: save the new order (only ids already in the queue)."""
    order = [str(x) for x in (request.json or {}).get("order", [])]
    with lock:
        d = load()
        if sorted(order) != sorted(d["queue"]):
            return jsonify(error="queue changed, reload"), 409
        d["queue"] = order
        save(d)
    return jsonify(ok=True)


@app.post("/api/shuffle")
def api_shuffle():
    import random
    with lock:
        d = load()
        random.shuffle(d["queue"])
        save(d)
    return jsonify(ok=True)


@app.post("/api/open-folder")
def api_open_folder():
    REELS.mkdir(exist_ok=True)
    subprocess.run(["open", str(REELS)], check=False)
    return jsonify(ok=True)


@app.get("/media/<rid>.mp4")
def media(rid):
    f = REELS / f"{Path(rid).name}.mp4"
    if not f.exists():
        abort(404)
    return send_file(f, mimetype="video/mp4", conditional=True)


@app.get("/")
def index():
    return Response(PAGE_FILE.read_text(encoding="utf-8"), mimetype="text/html")


PAGE_FILE = BASE / "page.html"
WORK_DIR = BASE / ".work"


if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    print(f"Open http://127.0.0.1:{PORT}")
    app.run(host="127.0.0.1", port=PORT, threaded=True)
