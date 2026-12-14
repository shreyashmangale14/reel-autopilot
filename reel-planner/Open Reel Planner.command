#!/bin/zsh
cd "$(dirname "$0")"
[[ -f ../config.sh ]] && source ../config.sh   # your @handle etc.
# Use the Python that has this app's libraries (Homebrew's newer python3 doesn't)
PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3
[ -x "$PY" ] || PY=$(command -v python3)
OLD=$(lsof -ti tcp:8770 -sTCP:LISTEN); [ -n "$OLD" ] && kill $OLD 2>/dev/null && sleep 1
echo "Starting Reel Planner... (keep this window open; it reminds you at each posting time)"
"$PY" -m pip install -q -U -r requirements.txt 2>/dev/null
(sleep 2 && open http://127.0.0.1:8770) &
"$PY" app.py
