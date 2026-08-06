#!/bin/bash
# Double-click this file in Finder to set up the visa slot monitor.
#
# It will: check Python, install dependencies into a local folder, help you set
# up free phone notifications, and send you a test alert to prove it works.
# Nothing is installed system-wide and nothing runs until you say so.

cd "$(dirname "$0")" || exit 1

B=$(tput bold 2>/dev/null); N=$(tput sgr0 2>/dev/null)
G=$(tput setaf 2 2>/dev/null); R=$(tput setaf 1 2>/dev/null); Y=$(tput setaf 3 2>/dev/null)

say()  { printf "\n%s%s%s\n" "$B" "$1" "$N"; }
ok()   { printf "  %s✓%s %s\n" "$G" "$N" "$1"; }
warn() { printf "  %s!%s %s\n" "$Y" "$N" "$1"; }
die()  { printf "\n  %s✗ %s%s\n\n" "$R" "$1" "$N"; printf "Press Return to close.\n"; read -r; exit 1; }

clear
cat <<'BANNER'
==========================================================
     US Visa Slot Monitor  --  setup
==========================================================

  This checks a public, crowdsourced slot-tracking website
  and alerts you when H-1B appointments are reported.

  It never touches your official visa account. It cannot
  book anything. It only tells you when to go look.

BANNER

# ---------------------------------------------------------------- 1. Python
say "Step 1 of 4 - Checking Python"
if ! command -v python3 >/dev/null 2>&1; then
  cat <<'EOF'

  Python 3 isn't installed. To get it, open the Terminal app
  and run this one command:

      xcode-select --install

  A dialog will pop up; click Install and wait (a few minutes).
  Then double-click START_HERE.command again.

EOF
  die "Python 3 not found"
fi
PYV=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,9) else 1)' \
  || die "Python $PYV is too old; this needs 3.9 or newer."
ok "Python $PYV"

# ---------------------------------------------------------- 2. Dependencies
say "Step 2 of 4 - Installing dependencies (local, not system-wide)"
if [ ! -d .venv ]; then
  python3 -m venv .venv || die "Could not create the .venv folder."
fi
# shellcheck disable=SC1091
source .venv/bin/activate || die "Could not activate .venv"
python -m pip install --quiet --upgrade pip >/dev/null 2>&1
if ! python -m pip install --quiet -r requirements-core.txt; then
  die "Dependency install failed. Are you online?"
fi
ok "Installed into ./.venv (delete that folder to undo everything)"

# --------------------------------------------------------------- 3. Safety
say "Step 3 of 4 - Verifying it cannot reach your visa account"
if python check_safety.py >/tmp/vsm_safety.log 2>&1; then
  ok "Confirmed: the official booking portal is unreachable from this tool"
else
  cat /tmp/vsm_safety.log
  die "Safety check FAILED. Do not run this. Something is wrong."
fi

# ------------------------------------------------- 4. Choose how to be alerted
say "Step 4 of 4 - How should alerts reach you?"
echo "  Push notification, email, SMS, phone call or Telegram."
echo "  You can pick several, and re-run this any time to change them."
echo ""
python setup_notifications.py || warn "Notification setup did not finish. Re-run: ./.venv/bin/python setup_notifications.py"

# ------------------------------------------------------------------- done
cat <<EOF

==========================================================
${G}Setup complete.${N}

${B}To start monitoring now${N} (keeps running while this window
is open, and while your Mac is awake):

    double-click  ${B}RUN_MONITOR.command${N}

${B}To change how you are alerted${N} (add email, SMS, a phone
call, or Telegram) re-run at any time:

    ./.venv/bin/python setup_notifications.py

${B}Important:${N} on your Mac it only checks while the Mac is
awake. For genuine 24/7 coverage see the "Always-on" section
of RUN_ME.md - that path is free but takes ~20 more minutes.

==========================================================

EOF
printf "Press Return to close this window.\n"
read -r
