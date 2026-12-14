"""Cloud reel poster for Instagram — runs on GitHub Actions, no Mac needed.

Each run:
  1. looks in the Google Drive folder for reels named N.mp4 (+ N.txt caption, + N.jpg original cover)
  2. takes the lowest number
  3. converts the video to H.264/AAC if Instagram wouldn't accept it
  4. posts it as a Reel through Instagram's official API
  5. moves N.mp4 + N.txt into the "Posted" subfolder (or renames them posted-N.* if moving isn't allowed)

Secrets (GitHub → Settings → Secrets and variables → Actions):
  IG_TOKEN          Instagram/Facebook access token (same one Reel Planner uses)
  IG_USER_ID        Instagram account id (17841…, from Meta for Developers)
  (Google Drive access needs no secret: GitHub signs in to Google keylessly via Workload Identity Federation)
  GDRIVE_FOLDER_ID  id of your reels folder in Google Drive
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
import google.auth
from google.oauth2 import service_account
from google.auth.transport.requests import Request

GRAPH_VERSION = "v27.0"
DRIVE = "https://www.googleapis.com/drive/v3"
NUMBERED = re.compile(r"^(\d+)\.mp4$", re.I)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


TRANSIENT = ("(temporary)", "timed out", "timeout", "temporarily", "try again", "unexpected error", "please retry",
             "connection", "reset by peer", "502", "503", "504", "500", "internal error", "service unavailable",
             "rate limit", "too many", "quota exceeded for quota metric")
ACCOUNT = ("access token", "oauth", "session", "not authorized", "expired", "permission", "suspend", "disabled",
           "restricted", "checkpoint", "user is not", "does not exist", "cannot be loaded", "unsupported get request",
           "unsupported post request", "application request limit", "content_publishing_limit")


def is_transient(err):
    m = str(err).lower()
    return isinstance(err, (requests.ConnectionError, requests.Timeout)) or any(w in m for w in TRANSIENT)


def is_account_problem(err):
    return any(w in str(err).lower() for w in ACCOUNT)


def retry(fn, *args, tries=4, wait=15, what="step", **kw):
    """Run fn; on a temporary problem wait and try again (15s, 30s, 60s)."""
    for attempt in range(1, tries + 1):
        try:
            return fn(*args, **kw)
        except Exception as e:  # noqa: BLE001
            if attempt == tries or not is_transient(e):
                raise
            log(f"{what}: temporary problem ({str(e)[:100]}), retrying in {wait}s ({attempt}/{tries - 1})")
            time.sleep(wait)
            wait *= 2


def env(name):
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"Missing secret {name}. Add it in GitHub → Settings → Secrets and variables → Actions.")
    return v


# ---------------- Google Drive ----------------
class Drive:
    def __init__(self, sa_json=""):
        scopes = ["https://www.googleapis.com/auth/drive"]
        if sa_json:  # optional: a downloaded key file
            self.creds = service_account.Credentials.from_service_account_info(json.loads(sa_json), scopes=scopes)
        else:  # keyless: GitHub signs in to Google through Workload Identity Federation
            self.creds, _ = google.auth.default(scopes=scopes)

    def _h(self):
        if not self.creds.valid:
            self.creds.refresh(Request())
        return {"Authorization": f"Bearer {self.creds.token}"}

    def list(self, folder_id):
        files, token = [], None
        while True:
            r = requests.get(f"{DRIVE}/files", headers=self._h(), params={
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": "nextPageToken, files(id, name, mimeType, size, appProperties)", "pageSize": 1000,
                "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", **({"pageToken": token} if token else {})},
                timeout=60)
            r.raise_for_status()
            data = r.json()
            files += data.get("files", [])
            token = data.get("nextPageToken")
            if not token:
                return files

    def download(self, file_id, dest):
        with requests.get(f"{DRIVE}/files/{file_id}", headers=self._h(), params={"alt": "media", "supportsAllDrives": "true"},
                          stream=True, timeout=300) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)

    def text(self, file_id):
        r = requests.get(f"{DRIVE}/files/{file_id}", headers=self._h(), params={"alt": "media", "supportsAllDrives": "true"}, timeout=60)
        r.raise_for_status()
        return r.content.decode("utf-8", errors="replace")

    def ensure_folder(self, parent, name):
        for f in self.list(parent):
            if f["name"] == name and f["mimeType"] == "application/vnd.google-apps.folder":
                return f["id"]
        r = requests.post(f"{DRIVE}/files", headers=self._h(), params={"supportsAllDrives": "true"}, json={
            "name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent]}, timeout=60)
        r.raise_for_status()
        return r.json()["id"]

    def replace_content(self, file_id, path, mime="video/mp4"):
        """Overwrite a Drive file's content (converted video or fixed cover); same file, same name."""
        with open(path, "rb") as f:
            r = requests.patch(f"https://www.googleapis.com/upload/drive/v3/files/{file_id}",
                               headers={**self._h(), "Content-Type": mime},
                               params={"uploadType": "media", "supportsAllDrives": "true"}, data=f.read(), timeout=600)
        r.raise_for_status()

    def make_public(self, file_id):
        r = requests.post(f"{DRIVE}/files/{file_id}/permissions", headers=self._h(),
                          params={"supportsAllDrives": "true"}, json={"type": "anyone", "role": "reader"}, timeout=60)
        r.raise_for_status()
        return r.json()["id"]

    def make_private(self, file_id, perm_id):
        requests.delete(f"{DRIVE}/files/{file_id}/permissions/{perm_id}", headers=self._h(),
                        params={"supportsAllDrives": "true"}, timeout=60)

    def set_props(self, file, **props):
        """Remember small facts on the Drive file itself (posted, strikes) so every run knows them."""
        r = requests.patch(f"{DRIVE}/files/{file['id']}", headers=self._h(), params={"supportsAllDrives": "true"},
                           json={"appProperties": {k: str(v) for k, v in props.items()}}, timeout=60)
        r.raise_for_status()

    def mark_failed(self, file):
        """Rename N.mp4 -> failed-N.mp4 so the queue moves on to the next reel."""
        requests.patch(f"{DRIVE}/files/{file['id']}", headers=self._h(), params={"supportsAllDrives": "true"},
                       json={"name": f"failed-{file['name']}"}, timeout=60)

    def archive(self, file, from_folder, to_folder):
        """Move into Posted/. If Drive doesn't allow moving, rename to posted-<name> so it's skipped next time."""
        r = requests.patch(f"{DRIVE}/files/{file['id']}", headers=self._h(), params={
            "addParents": to_folder, "removeParents": from_folder, "supportsAllDrives": "true"}, timeout=60)
        if r.ok:
            return "moved to Posted"
        r2 = requests.patch(f"{DRIVE}/files/{file['id']}", headers=self._h(), params={"supportsAllDrives": "true"},
                            json={"name": f"posted-{file['name']}"}, timeout=60)
        r2.raise_for_status()
        return "renamed posted-*"


# ---------------- video ----------------
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,r_frame_rate,sample_rate", "-of", "json", str(path)],
                         capture_output=True, text=True).stdout
    return json.loads(out or "{}").get("streams", [])


def instagram_ready(path):
    s = probe(path)
    v = next((x for x in s if x.get("codec_type") == "video"), {})
    a = next((x for x in s if x.get("codec_type") == "audio"), None)
    try:
        n, d = (v.get("r_frame_rate") or "30/1").split("/")
        fps = float(n) / float(d or 1)
    except Exception:  # noqa: BLE001
        fps = 30.0
    ok = (v.get("codec_name") in ("h264", "hevc") and int(v.get("width") or 0) <= 1920 and 23 <= fps <= 60
          and (a is None or (a.get("codec_name") == "aac" and int(a.get("sample_rate") or 0) <= 48000)))
    return ok, v.get("codec_name"), fps


def convert(src, dst, fps):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", "scale='min(1920,iw)':-2",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-ar", "48000", "-b:a", "128k", "-movflags", "+faststart"]
    if fps > 60:
        cmd += ["-r", "60"]
    elif fps < 23:
        cmd += ["-r", "30"]
    subprocess.run(cmd + [str(dst)], check=True)


def best_frame_offset(path):
    """Fallback cover: score frames (brightness x sharpness) and return the best one's time in ms."""
    try:
        from PIL import Image, ImageFilter, ImageStat
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    str(path)], capture_output=True, text=True).stdout.strip() or 0)
        if dur <= 1:
            return 0
        best, best_t = -1.0, 0.0
        steps = 24
        for i in range(1, steps):
            t = dur * i / steps
            out = Path(tempfile.gettempdir()) / f"frame_{i}.jpg"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=240:-2", str(out)], check=False)
            if not out.exists():
                continue
            img = Image.open(out).convert("L")
            bright = ImageStat.Stat(img).mean[0]                                      # 0..255
            sharp = ImageStat.Stat(img.filter(ImageFilter.FIND_EDGES)).var[0] ** 0.5   # detail
            if bright < 35 or bright > 235:                                           # too dark / blown out
                score = sharp * 0.2
            else:
                score = sharp * (1 - abs(bright - 130) / 255)
            if score > best:
                best, best_t = score, t
            out.unlink(missing_ok=True)
        return int(best_t * 1000)
    except Exception as e:  # noqa: BLE001
        log(f"best-frame picker skipped ({e})")
        return None


def clean_caption(text):
    seen = 0

    def keep(m):
        nonlocal seen
        seen += 1
        return m.group(0) if seen <= 30 else ""
    return re.sub(r"#\w+", keep, text).strip()[:2200]


# ---------------- Instagram ----------------
def graph_base(token):
    return "https://graph.instagram.com" if token.startswith("IG") else "https://graph.facebook.com"


def ig(method, base, path, token, **data):
    url = f"{base}/{GRAPH_VERSION}/{path}"
    r = (requests.get(url, params={**data, "access_token": token}, timeout=60) if method == "GET"
         else requests.post(url, data={**data, "access_token": token}, timeout=120))
    try:
        out = r.json()
    except ValueError:
        raise RuntimeError(f"Instagram HTTP {r.status_code}: {r.text[:120]}")
    if "error" in out:
        err = out["error"]
        raise RuntimeError(f"Instagram HTTP {r.status_code} code {err.get('code')}: {err.get('message')}"
                           + (" (temporary)" if err.get("is_transient") else ""))
    return out


def _finish(base, container, token, uid):
    for _ in range(60):
        st = retry(ig, "GET", base, container, token, fields="status_code,status", what="status")
        code = st.get("status_code")
        log(f"Instagram processing: {code}")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram couldn't process the video: {st.get('status', code)}")
        time.sleep(10)
    else:
        raise RuntimeError("Instagram took too long to process the video")
    media_id = retry(ig, "POST", base, f"{uid}/media_publish", token, creation_id=container, what="publish")["id"]
    try:
        return ig("GET", base, media_id, token, fields="permalink").get("permalink") or media_id
    except Exception:  # noqa: BLE001
        return media_id


def publish_direct(video, caption, token, uid, cover=None):
    """Upload the file bytes straight to Instagram."""
    base = graph_base(token)
    c = ig("POST", base, f"{uid}/media", token, media_type="REELS", upload_type="resumable",
           caption=caption, share_to_feed="true", **(cover or {}))
    data = video.read_bytes()
    log(f"uploading {len(data)/1e6:.1f} MB directly")
    r = requests.post(c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{GRAPH_VERSION}/{c['id']}",
                      headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data)),
                               "Content-Type": "application/octet-stream"}, data=data, timeout=900)
    if r.status_code != 200 or '"success":true' not in r.text.replace(" ", ""):
        raise RuntimeError(f"direct upload failed: {r.text[:160]}")
    return _finish(base, c["id"], token, uid)


def publish_from_url(url, caption, token, uid, cover=None):
    """Instagram's standard method: it downloads the video from a public link."""
    base = graph_base(token)
    log("asking Instagram to fetch the video from Drive")
    c = retry(ig, "POST", base, f"{uid}/media", token, media_type="REELS", video_url=url,
              caption=caption, share_to_feed="true", what="create post", **(cover or {}))
    return _finish(base, c["id"], token, uid)


# ---------------- main ----------------
def summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def instagram_ready_to_post(token, uid):
    """Health check: is the account reachable and allowed to publish? Returns (ok, reason)."""
    base = graph_base(token)
    try:
        me = retry(ig, "GET", base, uid, token, fields="username", what="account check")
        lim = retry(ig, "GET", base, f"{uid}/content_publishing_limit", token, fields="quota_usage,config",
                    what="limit check")
        d = (lim.get("data") or [{}])[0]
        used, total = d.get("quota_usage", 0), (d.get("config") or {}).get("quota_total", 50)
        if used >= total:
            return False, f"daily posting limit reached ({used}/{total})"
        return True, f"@{me.get('username', '?')} ok, {used}/{total} posts used today"
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:200]


def archive_pair(drive, folder, files):
    posted = retry(drive.ensure_folder, folder, "Posted", what="Posted folder")
    for f in files:
        if f:
            log(f"{f['name']}: {retry(drive.archive, f, folder, posted, what='archive')}")


def main():
    folder = env("GDRIVE_FOLDER_ID")
    drive = Drive(os.environ.get("GDRIVE_SA_JSON", "").strip())

    files = retry(drive.list, folder, what="Drive list")
    by_name = {f["name"]: f for f in files}
    props = lambda f: (f or {}).get("appProperties") or {}  # noqa: E731

    # 1) tidy up: reels already published (marked posted) but not yet moved -> move them now, never repost
    queue = []
    for f in files:
        m = NUMBERED.match(f["name"])
        if not m:
            continue
        n = int(m.group(1))
        if props(f).get("posted") == "1":
            log(f"reel {n} was already posted; moving it to Posted")
            archive_pair(drive, folder, [f, by_name.get(f"{n}.txt"), by_name.get(f"{n}.jpg")])
            continue
        queue.append((n, f))
    queue.sort(key=lambda x: x[0])
    log(f"{len(queue)} reel(s) waiting in Drive")
    if not queue:
        log("Nothing to post. Add N.mp4 + N.txt files to the Drive folder.")
        summary("### Drive connected ✓\n\nNo reels waiting in the folder.")
        return

    # 2) health check: if Instagram isn't usable right now, change nothing and try again next time
    token, uid = env("IG_TOKEN"), env("IG_USER_ID")
    ok, why = instagram_ready_to_post(token, uid)
    log(f"Instagram check: {why}")
    if not ok:
        log("⏸ Instagram can't accept posts right now. Nothing was changed; the same reel is tried next time.")
        summary(f"### ⏸ Paused this time\n\nInstagram not available: {why}\n\n"
                f"No reels were touched. It will try again automatically at the next posting time.")
        return  # exit cleanly: retry happens on the next schedule

    n, vfile = queue[0]
    tfile = by_name.get(f"{n}.txt")
    cfile = by_name.get(f"{n}.jpg")  # original cover (optional)
    caption = clean_caption(retry(drive.text, tfile["id"], what="caption")) if tfile else ""
    log(f"posting reel {n} ({len(caption)} caption characters)")

    try:
        link = post_one(drive, vfile, n, caption, token, uid, cfile)
    except Exception as e:  # noqa: BLE001
        if is_transient(e) or is_account_problem(e):
            log(f"⏸ reel {n} kept for next time (temporary/account problem): {str(e)[:200]}")
            summary(f"### ⏸ Reel {n} will be retried next time\n\n{str(e)[:300]}")
            return
        strikes = int(props(vfile).get("strikes", "0")) + 1
        if strikes < 2:
            retry(drive.set_props, vfile, strikes=strikes, what="save strike")
            log(f"reel {n} was rejected once; it will be tried again next time. Reason: {str(e)[:200]}")
            summary(f"### ⚠️ Reel {n} rejected once, will retry next time\n\n{str(e)[:300]}")
            return
        for f in (vfile, tfile, cfile):
            if f:
                retry(drive.mark_failed, f, what="mark failed")
        log(f"FAILED reel {n} twice; renamed failed-{n}.* so the next reel goes next time. Reason: {str(e)[:200]}")
        summary(f"### ❌ Reel {n} rejected twice and skipped\n\n{str(e)[:300]}\n\nRenamed failed-{n}.mp4 in Drive.")
        raise

    # 3) published: mark it immediately so it can never be posted twice, then move it
    try:
        retry(drive.set_props, vfile, posted=1, what="mark posted")
    except Exception as e:  # noqa: BLE001
        log(f"warning: couldn't mark posted ({e}); moving it right away instead")
    log(f"POSTED reel {n}: {link}")
    try:
        archive_pair(drive, folder, [vfile, tfile, cfile])
    except Exception as e:  # noqa: BLE001
        log(f"warning: couldn't move to Posted yet ({e}); the next run moves it (it is marked posted)")
    summary(f"### ✅ Posted reel {n}\n\n{link}\n\n{len(queue) - 1} reel(s) left in Drive.")
    return link


def is_cover_error(err):
    m = str(err).lower()
    return any(w in m for w in ("cover", "thumb", "image"))


def prepare_cover(drive, cfile, tmp):
    """Make sure N.jpg is a real JPEG Instagram accepts (fix it in Drive if needed), share it, and
    check the public link really serves the image. Returns ({"cover_url": ...}, permission_id)."""
    raw = tmp / "cover-in"
    retry(drive.download, cfile["id"], raw, what="cover download")
    s = probe(raw)
    v = next((x for x in s if x.get("codec_type") == "video"), {})
    if not s or not v.get("width"):
        raise RuntimeError("the cover file isn't a readable image")
    if v.get("codec_name") != "mjpeg" or raw.stat().st_size > 8_000_000 or int(v["width"]) > 1920:
        fixed = tmp / "cover.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-vf", "scale='min(1080,iw)':-2",
                        "-q:v", "3", str(fixed)], check=True)
        retry(drive.replace_content, cfile["id"], fixed, "image/jpeg", what="save fixed cover")
        log(f"cover was {v.get('codec_name')}; converted to JPEG in Drive")
    perm = retry(drive.make_public, cfile["id"], what="cover link")
    url = f"https://drive.usercontent.google.com/download?id={cfile['id']}&export=download&confirm=t"
    for attempt in range(4):  # sharing can take a moment to apply
        try:
            r = requests.get(url, timeout=60)
            if r.ok and r.content[:3] == b"\xff\xd8\xff":
                log(f"using the original cover {cfile['name']} ({len(r.content) // 1024} KB, public link checked)")
                return {"cover_url": url}, perm
        except requests.RequestException:
            pass
        time.sleep(5 * (attempt + 1))
    drive.make_private(cfile["id"], perm)
    raise RuntimeError("the public cover link didn't return the image")


def post_one(drive, vfile, n, caption, token, uid, cfile=None):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{n}.mp4"
        retry(drive.download, vfile["id"], src, what="download")
        ok, codec, fps = instagram_ready(src)
        video = src
        if not ok:
            log(f"converting {codec} video to H.264 for Instagram…")
            video = Path(tmp) / f"{n}-ig.mp4"
            convert(src, video, fps)

        # cover: the original creator's cover (N.jpg from Drive); the best frame only if there is none
        cover, cover_perm = None, None
        if cfile:
            try:
                cover, cover_perm = prepare_cover(drive, cfile, Path(tmp))
            except Exception as e:  # noqa: BLE001
                log(f"⚠️ couldn't use the Drive cover {n}.jpg ({str(e)[:150]}); picking the best frame instead")
        else:
            log(f"⚠️ no {n}.jpg cover in Drive for reel {n}")
        frame = None
        ms = best_frame_offset(video)
        if ms is not None:
            frame = {"thumb_offset": str(ms)}
        if not cover:
            cover = frame
            if frame:
                log(f"using the best frame at {ms / 1000:.1f}s as cover")

        try:
            link, errors = None, []
            for attempt in (1,):  # Instagram refuses direct uploads from GitHub, so the Drive link does the work
                try:
                    link = publish_direct(video, caption, token, uid, cover)
                    break
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e)[:160])
                    log(f"attempt {attempt} failed: {errors[-1]}")
                    time.sleep(15)
            if not link:  # fall back to a temporary public Drive link
                if video != src:
                    log("saving the H.264 version into Drive so Instagram gets a compatible file")
                    retry(drive.replace_content, vfile["id"], video, what="save H.264 copy")
                perm = retry(drive.make_public, vfile["id"], what="temporary link")
                try:
                    url = f"https://drive.usercontent.google.com/download?id={vfile['id']}&export=download&confirm=t"
                    try:
                        link = publish_from_url(url, caption, token, uid, cover)
                    except Exception as e:  # noqa: BLE001
                        if not (cover and "cover_url" in cover and is_cover_error(e)):
                            raise
                        log(f"⚠️ Instagram refused the cover image ({str(e)[:150]}); posting with the best frame")
                        link = publish_from_url(url, caption, token, uid, frame)
                except Exception as e:  # noqa: BLE001
                    raise RuntimeError(f"all upload methods failed. direct: {' | '.join(errors)} | link: {str(e)[:160]}")
                finally:
                    drive.make_private(vfile["id"], perm)
                    log("Drive link made private again")
        finally:
            if cover_perm:
                drive.make_private(cfile["id"], cover_perm)

    return link


if __name__ == "__main__":
    main()
