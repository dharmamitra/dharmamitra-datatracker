#!/usr/bin/env bash
# CI entry point (GitHub Actions): regenerate the log when a data repository has new commits or a new week has begun,
# and push the result. The private Tibetan repository is read with a read-only deploy key (secret TIBETAN_DEPLOY_KEY).
set -euo pipefail
cd "$(dirname "$0")/.."
W="${RUNNER_TEMP:-/tmp}/repos"; mkdir -p "$W"
if [ -n "${TIBETAN_DEPLOY_KEY:-}" ]; then
  mkdir -p ~/.ssh && printf '%s\n' "$TIBETAN_DEPLOY_KEY" > ~/.ssh/tibetan && chmod 600 ~/.ssh/tibetan
  ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts 2>/dev/null
fi
url() { if [ "$1" = dharmanexus-tibetan ]; then echo git@github.com:dharmamitra/$1.git; else echo https://github.com/dharmamitra/$1.git; fi; }
export GIT_SSH_COMMAND="ssh -i $HOME/.ssh/tibetan -o IdentitiesOnly=yes"

# what is stored vs. what is on GitHub now
python3 - > "$W/stored.txt" <<'PY'
import json
try: d = json.load(open("data/updates.json"))
except Exception: d = {}
print(d.get("generated_week", ""))
for k, v in d.get("heads", {}).items(): print(k, v)
PY
week=$(date -u +%G-W%V); changed=0
[ "$(head -1 "$W/stored.txt")" = "$week" ] || changed=1
for r in dharmanexus-sanskrit dharmanexus-tibetan dharmanexus-chinese dharmanexus-pali; do
  head=$(git ls-remote "$(url $r)" HEAD | cut -f1)
  [ -n "$head" ] || { echo "cannot read $r"; exit 1; }
  grep -q "^$r $head$" "$W/stored.txt" || { echo "$r: new commits ($head)"; changed=1; }
done
[ "${FORCE:-}" = true ] && changed=1
[ "$changed" = 1 ] || { echo "no new commits, nothing to do"; exit 0; }

for r in dharmanexus-sanskrit dharmanexus-tibetan dharmanexus-chinese dharmanexus-pali; do
  git clone -q --filter=blob:none --no-checkout "$(url $r)" "$W/$r"
done
python3 generate.py --repos-dir "$W" --no-fetch
git add index.html data
if git diff --cached --quiet; then echo "no change"; exit 0; fi
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -q -m "Update data log $(date -u +%F)"
git push -q
