#!/bin/zsh
# Weekday Slack digest, run by launchd (~/Library/LaunchAgents/com.pgtm.alerts.plist).
cd "$HOME/Projects/parallel-gtm-engine" || exit 1
echo "=== $(date '+%Y-%m-%d %H:%M') ==="
export PYTHONUNBUFFERED=1  # keep log lines even if the run is stopped
exec .venv/bin/pgtm alerts
