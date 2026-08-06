#!/bin/bash
# Double-click to start monitoring. Keep this window open.
# Close the window (or press Ctrl-C) to stop.

cd "$(dirname "$0")" || exit 1

B=$(tput bold 2>/dev/null); N=$(tput sgr0 2>/dev/null)
R=$(tput setaf 1 2>/dev/null); Y=$(tput setaf 3 2>/dev/null)

if [ ! -d .venv ]; then
  printf "\n  %sSetup hasn't been run yet.%s\n\n" "$R" "$N"
  printf "  Double-click START_HERE.command first.\n\n"
  printf "Press Return to close.\n"; read -r; exit 1
fi

# shellcheck disable=SC1091
source .venv/bin/activate

CONFIG=config.safe.yaml
[ -n "$1" ] && CONFIG="$1"

clear
cat <<EOF
==========================================================
  US Visa Slot Monitor -- running
==========================================================

  Config   : $CONFIG
  Checking : every 5 minutes
  Alerts   : ntfy push (+ email if configured)

  ${Y}Keep this window open.${N} Monitoring pauses when your
  Mac sleeps. System Settings > Lock Screen, set
  "Turn display off" to Never while you're waiting.

  Press Ctrl-C to stop.

----------------------------------------------------------

EOF

# caffeinate keeps the Mac awake while this runs, if available.
if command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i python -m vsm.main --config "$CONFIG" --daemon
else
  exec python -m vsm.main --config "$CONFIG" --daemon
fi
