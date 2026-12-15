#!/usr/bin/env bash
# Run from the extracted release on Ubuntu 24.04 with sudo bash deploy/install.sh.
set -euo pipefail
umask 022
cd "$(dirname "$0")/.."
app=/opt/star-cineplex
config=/etc/star-cineplex.env

install -d -m 755 "$app" "$app/app" "$app/static"
install -m 644 app/*.py "$app/app/"
install -m 644 static/* "$app/static/"
python3 -m venv "$app/.venv"
"$app/.venv/bin/python" -m pip install -r requirements.txt

if [[ ! -e "$config" ]]; then
    # Leave mail disabled until the operator supplies real credentials.
    install -m 600 /dev/null "$config"
    sed -E '/^(ADMIN_TOKEN|DB_PATH|SMTP_USER|SMTP_PASSWORD|EMAIL_FROM)=/d' .env.example > "$config"
    printf 'SMTP_USER=\nSMTP_PASSWORD=\nEMAIL_FROM=\n' >> "$config"
    python3 -c 'import secrets; print("ADMIN_TOKEN=" + secrets.token_hex(32))' >> "$config"
fi

install -m 644 deploy/star-cineplex.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable star-cineplex
systemctl restart star-cineplex
echo "Review $config with sudoedit, then run sudo systemctl restart star-cineplex."
