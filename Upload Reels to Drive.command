#!/bin/zsh
# Upload Reels to Drive
# Moves every finished reel (N.mp4 + N.txt caption + N.jpg cover) from reel-downloader/downloads into
# Google Drive > My Drive > <your folder>, using the official Google Drive app,
# then removes the Mac copy of each file once it has finished uploading.
# The cloud poster (GitHub) posts them from Drive at 05:00, 10:00, 15:00, 20:00 IST.
#
# Optional: pass another folder to move from, e.g.
#   "Upload Reels to Drive.command" "reel-planner/reels"

cd "$(dirname "$0")"
[[ -f config.sh ]] && source config.sh
SRC="${1:-reel-downloader/downloads}"
FOLDER_NAME="${DRIVE_FOLDER_NAME:-Reels Queue}"

echo "=========================================="
echo "   Upload Reels to Google Drive"
echo "=========================================="

# Find the Google Drive app's folder on this Mac (DRIVE_ACCOUNT from config.sh preferred)
DRIVE_ROOT=""
for d in ${DRIVE_ACCOUNT:+~/Library/CloudStorage/GoogleDrive-$DRIVE_ACCOUNT} ~/Library/CloudStorage/GoogleDrive-*(N); do
  [[ -d "$d/My Drive" ]] && { DRIVE_ROOT="$d/My Drive"; break; }
done
if [[ -z "$DRIVE_ROOT" ]]; then
  echo "Google Drive app isn't set up on this Mac."
  echo "Open the 'Google Drive' app and sign in with your Google account, then run this again."
  read -k1 "?Press any key to close"; exit 1
fi
DEST="$DRIVE_ROOT/$FOLDER_NAME"
if [[ ! -d "$DEST" ]]; then
  echo "Can't find '$FOLDER_NAME' in Google Drive ($DRIVE_ROOT)."
  echo "Create that folder in Google Drive, or set DRIVE_FOLDER_NAME in config.sh."
  read -k1 "?Press any key to close"; exit 1
fi

mkdir -p "$SRC"
# finished files only: not modified in the last 30 seconds (still downloading otherwise)
TXT=("${(@f)$(find "$SRC" -maxdepth 1 -name '*.txt' -mtime +30s 2>/dev/null)}")
JPG=("${(@f)$(find "$SRC" -maxdepth 1 -name '*.jpg' -mtime +30s 2>/dev/null)}")
MP4=("${(@f)$(find "$SRC" -maxdepth 1 -name '*.mp4' -mtime +30s 2>/dev/null)}")
TXT=(${TXT:#}); JPG=(${JPG:#}); MP4=(${MP4:#})
if (( ${#TXT} == 0 && ${#MP4} == 0 )); then
  echo "Nothing to upload: $SRC is empty."
  read -k1 "?Press any key to close"; exit 0
fi
echo "Moving ${#MP4} video(s), ${#TXT} caption(s) and ${#JPG} cover(s) into Google Drive › $FOLDER_NAME …"

moved=0; skipped=0
# captions and covers first, so the cloud never sees a video without them
for f in "${TXT[@]}" "${JPG[@]}" "${MP4[@]}"; do
  name="${f:t}"
  if [[ -e "$DEST/$name" ]]; then
    echo "  skip $name (already in Drive)"; skipped=$((skipped+1)); continue
  fi
  if mv "$f" "$DEST/$name"; then moved=$((moved+1)); else echo "  could not move $name"; fi
done

echo
echo "✅ Moved $moved file(s) to Google Drive (skipped $skipped already there)."
echo
# Free Mac space: once the Drive app has uploaded a file, remove its local copy (it stays in Drive).
# Files still uploading are refused by macOS, so nothing can be lost.
FREE="$PWD/tools/free-space"
# first run: build the tiny helper (needs Xcode command line tools: xcode-select --install)
[[ -x "$FREE" ]] || swiftc -O tools/free-space.swift -o "$FREE" 2>/dev/null
if [[ ! -x "$FREE" ]]; then
  echo "(free-space helper missing; Mac copies will be cleared later by Google Drive itself)"
else
  pgrep -x "Google Drive" >/dev/null || { echo "Starting Google Drive app…"; open -a "Google Drive"; sleep 10; }
  echo "Waiting for Google Drive to upload, then removing the Mac copies…"
  echo "(You can close this window anytime: uploads continue, and the next run frees the rest.)"
  while true; do
    out=$("$FREE" "$DEST"); w=${out##*waiting=}
    if [[ "$w" == "0" ]]; then echo "✅ Everything is uploaded and removed from this Mac."; break; fi
    printf "\r  still uploading: %s file(s)…   " "$w"
    sleep 30
  done
fi
read -k1 "?Press any key to close"
