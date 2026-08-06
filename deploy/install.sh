#!/usr/bin/env bash
# Install the monitor as a systemd service on a fresh Ubuntu/Debian VM.
# Tested shape: Oracle Cloud Always Free ARM (Ampere A1), Ubuntu 22.04/24.04.
#
#   sudo bash deploy/install.sh
#
set -euo pipefail

APP_DIR=/opt/vsm
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo." >&2
  exit 1
fi

echo "==> Installing system packages"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip

echo "==> Creating service user and directory"
id -u vsm &>/dev/null || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin vsm
mkdir -p "$APP_DIR"

echo "==> Copying application"
cp -r "$SRC_DIR/vsm" "$SRC_DIR/requirements.txt" "$APP_DIR/"
[[ -f "$APP_DIR/config.yaml" ]] || cp "$SRC_DIR/config.yaml" "$APP_DIR/"

echo "==> Creating virtualenv"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

if [[ ! -f "$APP_DIR/.env" ]]; then
  cat > "$APP_DIR/.env" <<'EOF'
# Fill these in, then: sudo systemctl restart vsm
NTFY_TOPIC=
SMTP_USER=
SMTP_PASS=
TG_API_ID=
TG_API_HASH=
TG_PHONE=
TG_BOT_TOKEN=
TG_BOT_CHAT_ID=
TWILIO_SID=
TWILIO_TOKEN=
TWILIO_FROM=
EOF
  echo "    -> created $APP_DIR/.env (fill it in)"
fi

chown -R vsm:vsm "$APP_DIR"
chmod 600 "$APP_DIR/.env"

echo "==> Installing systemd unit"
cp "$SRC_DIR/deploy/vsm.service" /etc/systemd/system/vsm.service
systemctl daemon-reload
systemctl enable vsm

cat <<EOF

Installed to $APP_DIR

Next:
  1. sudo nano $APP_DIR/.env          # add your secrets
  2. sudo nano $APP_DIR/config.yaml   # add Telegram channels, enable sources
  3. If using the Telegram source, log in ONCE interactively so the session
     file exists (it needs the code Telegram texts you):
       sudo -u vsm $APP_DIR/.venv/bin/python -c \\
         "from telethon import TelegramClient; import os; \\
          TelegramClient('$APP_DIR/tg.session', int(os.environ['TG_API_ID']), \\
          os.environ['TG_API_HASH']).start()"
  4. sudo -u vsm $APP_DIR/.venv/bin/python -m vsm.main --test   # verify alerts
  5. sudo systemctl start vsm
     journalctl -u vsm -f

EOF
