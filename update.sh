#!/usr/bin/env bash
# Regenerate the log from the latest repository histories and publish it if anything but the timestamp changed.
# Run daily from cron on the data machine (the Tibetan repository is private, so this needs local clones).
set -euo pipefail
cd "$(dirname "$0")"
git pull -q --ff-only
python3 generate.py --repos-dir "${REPOS_DIR:-$HOME/data}" > /dev/null
if git diff --quiet -I 'Generated [0-9-]* [0-9:]* UTC' -- index.html data notes; then
  git checkout -q -- index.html data; exit 0
fi
git add index.html data notes
git commit -q -m "Update data log $(date -u +%F)"
git push -q
