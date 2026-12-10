#!/bin/zsh
# Refresh the finserv demo with new trigger events and redeploy it to the link-only URL.
# Run by launchd every other day (~/Library/LaunchAgents/com.pgtm.demo-refresh.plist).
# Steps: pull Parallel monitor events, trigger and pull Exa monitors, rebuild the share app
# (emails masked), check it, copy it into the site folder, deploy to Vercel prod, check the live copy.
# Any failed step stops the run before deploy, so the live site keeps the last good build.
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export PYTHONUNBUFFERED=1
ROOT="$HOME/Projects/parallel-gtm-engine"
cd "$ROOT"
# The link-only path and host stay out of the repo: they live in gitignored files under out/.
SLUG=$(cat out/finserv/site_slug.txt)          # the secret path segment
HOST=$(cat out/finserv/site_host.txt)          # e.g. https://demos.example.com
URL="$HOST/$SLUG"
[[ -n "$SLUG" && -n "$HOST" && -d "out/finserv/site/.vercel" ]] || { echo "missing site_slug.txt, site_host.txt or Vercel link"; exit 1; }
echo "=== $(date '+%Y-%m-%d %H:%M') ==="

# One run at a time.
LOCK="$ROOT/out/finserv/.demo_refresh.lock"
if ! mkdir "$LOCK" 2>/dev/null; then echo "another refresh is running; skipping"; exit 0; fi
trap 'rmdir "$LOCK"' EXIT

.venv/bin/pgtm --workspace finserv signals pull
.venv/bin/pgtm --workspace finserv exa signals
.venv/bin/pgtm --workspace finserv app --share

# Check the build before it leaves this machine.
.venv/bin/python -I - out/finserv/app_share/data.json <<'EOF'
import json, re, sys
raw = open(sys.argv[1]).read()
d = json.loads(raw)
n_acc = len(d["accounts"])
n_sig = sum(len(r.get("signals") or []) for a in d["accounts"] for r in a["v"].values())
emails = re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", raw)
unmasked = [e for e in emails if "***@" not in e]
print(f"check: {n_acc} accounts, {n_sig} events, {len(unmasked)} unmasked emails")
if n_acc < 50 or n_sig == 0 or unmasked:
    sys.exit("check failed: not deploying")
EOF

cp out/finserv/app_share/index.html out/finserv/app_share/data.json "out/finserv/site/$SLUG/"
(cd out/finserv/site && npx -y vercel@68.0.0 deploy --prod --yes)  # project and team come from site/.vercel

GEN=$(jq -r .generated out/finserv/app_share/data.json)
LIVE=$(curl -fsS "$URL/data.json?t=$(date +%s)" | jq -r .generated)
if [[ "$LIVE" != "$GEN" ]]; then echo "live site shows $LIVE, expected $GEN"; exit 1; fi
echo "deployed: $URL/ ($GEN)"
