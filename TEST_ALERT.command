#!/bin/bash
# Double-click to send a test alert to your phone and diagnose any problem.

cd "$(dirname "$0")" || exit 1

B=$(tput bold 2>/dev/null); N=$(tput sgr0 2>/dev/null)
G=$(tput setaf 2 2>/dev/null); R=$(tput setaf 1 2>/dev/null); Y=$(tput setaf 3 2>/dev/null)
ok()   { printf "  %s✓%s %s\n" "$G" "$N" "$1"; }
bad()  { printf "  %s✗%s %s\n" "$R" "$N" "$1"; }
warn() { printf "  %s!%s %s\n" "$Y" "$N" "$1"; }
fin()  { printf "\nPress Return to close.\n"; read -r; exit "${1:-0}"; }

clear
printf "%s==========================================================%s\n" "$B" "$N"
printf "%s  Notification test%s\n" "$B" "$N"
printf "%s==========================================================%s\n\n" "$B" "$N"

[ -d .venv ] || { bad "Setup hasn't run yet - double-click START_HERE.command first."; fin 1; }
# shellcheck disable=SC1091
source .venv/bin/activate

# --- 1. is anything configured at all? --------------------------------------
printf "%s1. Configuration%s\n" "$B" "$N"
if [ ! -f .env ]; then
  bad "No .env file. Run START_HERE.command."
  fin 1
fi
TOPIC=$(grep '^NTFY_TOPIC=' .env 2>/dev/null | cut -d= -f2-)
if [ -z "$TOPIC" ]; then
  bad "No NTFY_TOPIC set. Run: ./.venv/bin/python setup_notifications.py"
  fin 1
fi
ok "ntfy topic configured (${#TOPIC} characters)"

python - <<'PY'
from vsm import config as cm
c = cm.load('config.safe.yaml'); cm.validate(c)
live = [n for n in ('ntfy','email','telegram_bot','sms','call')
        if getattr(c.notifications, n).enabled]
print("  Channels that will fire: " + (", ".join(live) if live else "NONE"))
PY

# --- 2. can this Mac reach ntfy.sh? -----------------------------------------
printf "\n%s2. Connectivity%s\n" "$B" "$N"
if curl -sS -m 10 -o /dev/null -w '%{http_code}' https://ntfy.sh/ 2>/dev/null | grep -qE '^(200|30[0-9])$'; then
  ok "ntfy.sh is reachable"
else
  warn "Could not reach ntfy.sh. Check your internet / VPN / firewall."
fi

# --- 3. send it --------------------------------------------------------------
printf "\n%s3. Sending the test%s\n" "$B" "$N"
OUT=$(python -m vsm.main --config config.safe.yaml --test 2>&1)
echo "$OUT" | sed 's/^/  /'

printf "\n%s==========================================================%s\n" "$B" "$N"
if echo "$OUT" | grep -qE "ntfy +sent"; then
  ok "Sent successfully."
  cat <<EOF

  ${B}Look at your phone now.${N} You should see:

      "Visa slot: H-1B Interview @ Hyderabad"

  ${B}If it arrived${N} - you're done. Everything works.

  ${B}If it did NOT arrive${N}, the message left this Mac fine,
  so the problem is on the phone side:

    1. Open the ntfy app -> is the topic subscribed, spelled
       EXACTLY as in your .env? (it is case-sensitive)
    2. iPhone: Settings > Notifications > ntfy > Allow On
    3. Android: Settings > Apps > ntfy > Notifications on, and
       exclude ntfy from battery optimisation
    4. Try opening the ntfy app and pulling down to refresh -
       if the message is there but you got no banner, it's a
       phone notification-permission problem, not this tool.

EOF
elif echo "$OUT" | grep -q "no channels enabled"; then
  bad "No channels are enabled."
  echo "     Run: ./.venv/bin/python setup_notifications.py"
else
  bad "Send failed. The error is in the output above."
  cat <<EOF

  Most common causes:
    - no internet, or a VPN/firewall blocking ntfy.sh
    - the topic in .env contains a stray space or quote

  To see full detail:
      source .venv/bin/activate
      python -m vsm.main --config config.safe.yaml --test

EOF
fi
fin 0
