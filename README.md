# Star Cineplex Ticket Tracker

The tracker checks **Avengers: Doomsday** at startup and **every minute** by default.
It sends **Telegram alerts, email, or both** during the first check that verifies
availability. Tickets can open between checks. Network and delivery delays can add time.

The tracker reads the public movie and show data that Star Cineplex loads in the
browser. It checks the movie, branch, sale status, online seat allocation, remaining
seats, Dhaka showtime and online sales cutoff. It then opens the official seat link
without reserving seats. **Bashundhara City** appears first in alerts.

## Run on AWS EC2

Use Ubuntu Server 24.04 LTS with an EBS root volume. Keep the instance running.
[Allow SSH from your IP](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-rules-reference.html)
on TCP 22. Keep port 8000 private. Allow outbound HTTPS and, if using email, your SMTP port.

### 1. Upload from Windows

From the project root in PowerShell, replace the key path and host. Skip the
`tar` command if you already have the release archive in `dist/`.

```powershell
$key = "C:\Keys\tracker.pem"
$server = "ubuntu@YOUR_EC2_PUBLIC_DNS"
New-Item -ItemType Directory -Force dist
tar -czf dist/star-cineplex-ec2.tar.gz --exclude=__pycache__ app static deploy tools tests requirements.txt .env.example README.md
scp -i $key dist/star-cineplex-ec2.tar.gz "${server}:~/"
ssh -i $key -L 8000:127.0.0.1:8000 $server
```

### 2. Install on the instance

Run these commands in the SSH session.

```bash
sudo apt-get update
sudo apt-get install -y python3-venv
mkdir -p ~/tracker
tar -xzf ~/star-cineplex-ec2.tar.gz -C ~/tracker
cd ~/tracker
sudo bash deploy/install.sh
sudoedit /etc/star-cineplex.env
```

The installer generates a private `ADMIN_TOKEN`. Copy it for the dashboard.
For Telegram, follow the [bot setup](#telegram-bot) below. Email is optional.
For email set `SMTP_USER`, `SMTP_PASSWORD` and `EMAIL_FROM`. For Gmail use your email
address as user and sender, and a Google app password with SMTP port 587.
Keep credentials off GitHub. For existing configurations set `CHECK_EVERY_MINUTES=1`.

```bash
sudo systemctl restart star-cineplex
sudo systemctl status star-cineplex --no-pager
curl -fsS http://127.0.0.1:8000/api/status
```

Wait for startup if needed. Confirm `interval_minutes` is 1 and `last_check_ok`
becomes true. View service logs with `sudo journalctl -u star-cineplex -n 50`.

### 3. Dashboard and optional email

With the tunnel open, visit [the dashboard](http://127.0.0.1:8000), enter the
admin token and choose **Unlock**. For email, add a recipient, use **Send test email** and
confirm delivery. **Check now** runs an additional check. Closing SSH leaves the
service running. Reconnect with the same SSH command to reopen the dashboard.

Systemd starts one worker on boot and restarts it after failure. SQLite stores
recipients and successful alerts in `/var/lib/star-cineplex/tracker.db`. Each
movie, branch and recipient combination gets one successful alert. Failed
deliveries retry independently on later checks while tickets remain available.

To update, upload and extract a fresh archive and rerun the installer. It preserves
the config and database. Back up both before replacing or
[terminating the instance](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html).
Stop any previous deployment before enabling the same recipients on EC2.
A new database starts with empty alert history.

## Telegram bot

1. In Telegram, send `/newbot` to [@BotFather](https://t.me/BotFather) and follow
   [Telegram's setup instructions](https://core.telegram.org/bots/tutorial#obtain-your-bot-token).
   Keep the token private. Use a dedicated bot with one running tracker.
2. On EC2 run `sudoedit /etc/star-cineplex.env`. Set `TELEGRAM_BOT_TOKEN` to the
   token and leave `TELEGRAM_ADMIN_ID` empty. Add these keys if upgrading.
   For local development use `.env` instead.
3. Run `sudo systemctl restart star-cineplex`. Open your new bot in a private
   chat, press **Start**, and send `/id` to get your numeric Telegram user ID.
4. Set `TELEGRAM_ADMIN_ID` to that number on the server and restart again.
   Send `/start` for shortcuts, then `/test` and `/check`. Telegram alerts are on
   by default once both values are set. SMTP can stay blank.

Only the configured account can control the tracker and receive alerts in its
private chat. The ID lookup only returns the caller's own ID. Group messages and
commands older than five minutes are ignored. The bot uses [long polling](https://core.telegram.org/bots/api#getupdates)
over outbound HTTPS. Keep webhooks disabled for this bot.

| Command | Action |
| --- | --- |
| `/status`, `/check` | Show the latest result or run a new check. |
| `/settings`, `/help` | Show current preferences or the command menu. |
| `/movie avengers-doomsday` | Switch the tracked film for all recipients. An official movie URL also works. |
| `/branches` | List the current branch names available for selection. |
| `/branches Bashundhara City, SKS Tower` | Replace the watched branches. |
| `/primary SKS Tower` | Show this watched branch first. |
| `/interval 1` | Change the schedule to every minute. Accepts 1–1440 minutes. |
| `/alerts off`, `/alerts on` | Mute or resume Telegram alerts. Email and scanning continue. |
| `/emails`, `/addemail me@example.com`, `/removeemail me@example.com` | Manage email recipients. |
| `/reset` | Restore tracking and Telegram defaults. Keep recipients and notification history. |

The bot saves preferences in SQLite. They override the corresponding environment
settings across restarts until you use `/reset`. Successful alerts stay recorded
when you mute alerts or switch movies. Use the server configuration file for secrets.

## Local development

Use Python 3.12 from the repository root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` to replace the example admin token and configure your alert channels. Keep `MOVIE_TITLE`
and `MOVIE_URL` aligned. Use unique English branch names in `KNOWN_BRANCHES`.
Run `python -m tools.inspect_site` to inspect availability without sending email.
Start the dashboard with `uvicorn app.main:app --port 8000 --workers 1`.
