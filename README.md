# Star Cineplex Ticket Tracker

The tracker checks every film on your watchlist at startup and **every minute** by default.
It starts with **Avengers: Doomsday**. Send `/movies` to the Telegram bot to add more films.
It sends **Telegram alerts, email, or both** during the first check that verifies
availability. Tickets can open between checks. Network and delivery delays can add time.

The tracker reads the public movie and show data that Star Cineplex loads in the
browser. It checks the movie, branch, sale status, online seat allocation, remaining
seats, Dhaka showtime and online sales cutoff. It then opens the official seat link
without reserving seats. If the website denies the tracker access to that seat
page (HTTP 403), confirmed online inventory still triggers an alert. The alert
marks the seat page as unverified so you can open it in your browser.
Your primary branch appears first in alerts.

## Run on AWS EC2

Already connected in the AWS browser terminal? Skip to [step 3](#3-clone-and-install-on-ec2).
The tracker runs when your PC is off. Keep the EC2 instance running
and stop any older tracker that uses the same Telegram bot or recipients.

### 1. Launch a Linux instance in the AWS console

1. Sign in to the [EC2 console](https://console.aws.amazon.com/ec2/), select your
   preferred AWS Region, and choose **Launch instance**.
2. Under **Name and tags**, enter `cineplex-tracker`.
3. Under **Application and OS Images**, select **Amazon Linux 2023** or
   **Ubuntu Server 24.04 LTS** with **64-bit (x86)** architecture.
4. Under **Instance type**, choose `t3.micro` if available. One instance is enough.
5. Under **Key pair (login)**, choose **Create new key pair**. Name it
   `cineplex-tracker`, select **RSA** and **.pem**, then choose **Create key pair**.
   Save `cineplex-tracker.pem` privately on your PC. Keep it out of Git.
6. Under **Network settings**, use the default VPC and a public subnet. Set
   **Auto-assign public IP** to **Enable**. For browser access, allow SSH
   (TCP 22) from the [EC2 Instance Connect prefix list](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-connect-prerequisites.html)
   for your Region, such as `com.amazonaws.ap-south-1.ec2-instance-connect` in Mumbai.
   For direct SSH from your PC, allow SSH from **My IP** in a separate rule.
   Leave inbound HTTP, HTTPS and port 8000 closed. Keep the default outbound rules for updates, GitHub, Star
   Cineplex, Telegram and optional email.
7. Under **Configure storage**, use an EBS root volume, for example 8 GiB of
   `gp3`. Review the summary and costs for [EC2](https://aws.amazon.com/ec2/pricing/),
   [EBS](https://aws.amazon.com/ebs/pricing/) and [public IPv4](https://aws.amazon.com/vpc/pricing/).
8. Choose **Launch instance**, then **View all instances**. Select
   `cineplex-tracker`. Wait until it is **Running** and the status checks pass.
   Copy its **Public IPv4 address** from **Details**.

AWS references cover the [launch wizard](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-launch-instance-wizard.html)
and [SSH security group rules](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-rules-reference.html).

### 2. Connect to your server

**AWS browser terminal** — Select the running instance and choose **Connect**
→ **EC2 Instance Connect** → **Connect using a Public IP**. Use `ec2-user` for
Amazon Linux or `ubuntu` for Ubuntu. Choose **Connect** and continue to step 3.
You can install, configure and use the Telegram bot entirely from this terminal.
See [AWS connection instructions](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-connect-methods.html).

**Windows PowerShell** — Use this option for a private dashboard tunnel.

Replace `YOUR_EC2_PUBLIC_IP` with the address from step 1. Adjust the key path
if you saved the file elsewhere. The SSH tunnel lets you use the dashboard
privately from your PC.

```powershell
$key = "$HOME\Downloads\cineplex-tracker.pem"
$server = "ec2-user@YOUR_EC2_PUBLIC_IP"
ssh -i $key -o ExitOnForwardFailure=yes -L 127.0.0.1:8000:127.0.0.1:8000 $server
```

For Ubuntu replace `ec2-user` with `ubuntu`. On first connection, [verify the SSH host fingerprint](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/connection-prereqs-general.html)
before accepting it. Run the remaining Bash commands on EC2.

### 3. Clone and install on EC2

Choose the package command for your server. Check `cat /etc/os-release` if unsure.

**Amazon Linux 2023** uses [versioned Python commands](https://docs.aws.amazon.com/linux/al2023/ug/python.html).
The installer uses Python 3.12 alongside the system Python.

```bash
sudo dnf install -y git python3.12 python3.12-pip nano
```

**Ubuntu Server 24.04 LTS**

```bash
sudo apt-get update
sudo apt-get install -y git python3-venv curl nano
```

**On either system**, clone the public repository and run the installer.
If you already cloned it, follow step 6 to update your copy.

```bash
cd ~
git clone --branch main https://github.com/Nik9ight/cineplexAlart.git
cd ~/cineplexAlart
sudo bash deploy/install.sh
```

The installer copies the application to `/opt/star-cineplex`, installs its Python
dependencies, and starts one systemd worker. It enables startup on boot and
restarts the worker after failure. The first install generates an `ADMIN_TOKEN`
in `/etc/star-cineplex.env`. Keep all credentials in that file on EC2.

### 4. Configure Telegram, email, or both

Open the service configuration. In nano, save with **Ctrl+O**, press **Enter**,
then exit with **Ctrl+X**. Keep the generated `ADMIN_TOKEN` for dashboard access.

```bash
SUDO_EDITOR=nano sudoedit /etc/star-cineplex.env
```

**Telegram** — Send `/newbot` to [@BotFather](https://t.me/BotFather) and follow
[Telegram’s instructions](https://core.telegram.org/bots/tutorial#obtain-your-bot-token).
Enter the token after `TELEGRAM_BOT_TOKEN=` and leave `TELEGRAM_ADMIN_ID=` blank
for now. Use a dedicated bot.

**Email** — Set `SMTP_USER`, `SMTP_PASSWORD` and `EMAIL_FROM`. For Gmail use
your email address for the user and sender, an app password, and port 587.
For Telegram alone, leave the email credentials blank.

Save the file and apply the settings.

```bash
sudo systemctl restart star-cineplex
```

**Finish Telegram setup** by opening a private chat with your new bot. Tap
**Start** and send `/id`. Reopen the file, put the numeric ID after
`TELEGRAM_ADMIN_ID=`, save and restart.

```bash
SUDO_EDITOR=nano sudoedit /etc/star-cineplex.env
sudo systemctl restart star-cineplex
```

Send `/start`, `/test` and `/check` to confirm the bot replies. See the
[Telegram commands](#telegram-bot) to manage your watchlist, branches and interval.

### 5. Verify monitoring and open the dashboard

```bash
sudo systemctl is-enabled star-cineplex
sudo systemctl is-active star-cineplex
curl -fsS http://127.0.0.1:8000/api/status | python3.12 -m json.tool
```

Expect `enabled` and `active`. Once the first scan finishes, look for
`"last_check_ok": true` and `"interval_minutes": 1` with the default settings.
For Telegram, also check `"telegram_enabled": true`. If startup is still in
progress, repeat the last command after a few seconds.

The AWS browser terminal doesn't forward ports to your PC. For the optional
dashboard, start the PowerShell tunnel in step 2 and open
[the dashboard](http://127.0.0.1:8000) on your PC.
The overview refreshes every 10 seconds. Choose **Unlock admin**, enter the
`ADMIN_TOKEN` from `/etc/star-cineplex.env`, then select **Unlock**.

- **Overview** shows availability and booking links for the selected movie.
  Use **Check now** to scan the entire watchlist immediately.
- **Watchlist** → **Add movie** lets you search the Star Cineplex catalog,
  filter by release status and choose **Track**. Use **View branches** to
  inspect a movie or the trash icon to stop tracking it.
- **Activity** filters recent checks, alerts and failures by movie.
- **Settings** lets you change the check interval, choose branches and a
  primary branch, manage email recipients, and send test alerts. Pausing
  Telegram alerts leaves the private admin bot available for commands.

Dashboard and Telegram changes use the same saved preferences. Choose
**Lock admin** to clear the token from this tab before closing SSH.
Repeat step 2 whenever you need the dashboard.

### 6. Update an existing installation

Run these commands on EC2 after changes reach GitHub. The installer deploys
the new code from your checkout and restarts the service.

```bash
cd ~/cineplexAlart
git pull --ff-only origin main
sudo bash deploy/install.sh
sudo systemctl status star-cineplex --no-pager
```

Updates preserve `/etc/star-cineplex.env` and `/var/lib/star-cineplex/tracker.db`.
Back up both before replacing or [terminating the instance](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html).
The database stores preferences, recipients and alert history. Each movie,
branch and recipient gets one successful alert per date preference. Failed
deliveries retry independently while tickets remain available.

### Troubleshooting

- **SSH times out** — Check the instance’s current public IP and update the
  SSH rule to **My IP** if your network changed.
- **Permission denied (publickey)** — Use `ec2-user` for Amazon Linux or
  `ubuntu` for Ubuntu and the matching
  `.pem` file. Check [private key permissions](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/connection-prereqs-general.html).
- **Local port 8000 is busy** — Use `-L 127.0.0.1:8001:127.0.0.1:8000` in step 2
  and open [port 8001](http://127.0.0.1:8001) on your PC.
- **Service or bot is unresponsive** — Run `sudo journalctl -u star-cineplex -n 50 --no-pager`
  on EC2. Check the settings in step 4 and restart after edits.

## Telegram bot

### Browse and track movies

1. Send `/movies`, `/nowshowing`, `/upcoming` or `/search Avengers`. The bot fetches
   the active Star Cineplex catalog. Use **Next** and **Previous** to browse five
   titles at a time. A release date can appear before bookings open.
2. Match the number beside a film to **Track** or **View movie** below the list.
   Tracking starts a check for the whole watchlist. Each film uses the same
   branches, interval and recipients, with separate booking links and alert history.
3. Send `/watchlist` to review selections. Use **Remove** to stop tracking a movie.
   Removing the last film pauses ticket checks until you add another. Re-adding
   a film keeps previously delivered alerts recorded.

The watchlist survives restarts. Existing installations keep their selected film
when upgrading. Request a fresh list if an old button expires after a restart.
The catalog's **Now showing** label alone never triggers a ticket alert.

### Choose alerts for a movie

In **Overview** or **Watchlist**, click the date under the movie title.
Choose either alert or both, then select **Save alerts**. You can also choose
these options in **Add movie** before pressing **Track**.

For a movie already on your watchlist, choose **Add date** in **Watchlist**
or **Add movie**. Pick the show date, leave **Any date alert** checked and
choose **Save alerts**. Use **Edit alerts** to change an existing date.

- **Any date** alerts you when tickets first go on sale for any show date.
- **Preferred date** alerts you when tickets go on sale for the selected
  show date in Dhaka, even if you already received an Any date alert.

With both enabled, the same show can trigger two separately labeled messages.
Each alert retries independently. Changing the preferred date keeps the
Any date setting and delivery history. Once the date passes, the general
alert can still run. Existing movies keep their previous settings.

In Telegram, use the slug shown by `/watchlist`.

- `/addmovie dune-part-three 2026-12-18` adds a movie with both alerts.
  For a tracked movie it sets the preferred date in place and keeps the
  current Any date setting. Append `only` for just the preferred date.
- `/date dune-part-three 2026-12-18` sets or changes the preferred alert.
- `/anydate dune-part-three off` leaves only the preferred alert.
- `/anydate dune-part-three on` enables the general alert.
- `/date dune-part-three any` returns to Any date only.

### Commands and access

For local development, use the same token and numeric ID in `.env` and restart
Uvicorn after each edit. Run only one tracker per bot token.

Only the configured account can control the tracker and receive alerts in its
private chat. The ID lookup only returns the caller's own ID. Group messages and
commands older than five minutes are ignored. The bot uses [long polling](https://core.telegram.org/bots/api#getupdates)
over outbound HTTPS. Keep webhooks disabled for this bot.

| Command | Action |
| --- | --- |
| `/movies`, `/upcoming`, `/nowshowing` | Browse all active, upcoming or currently showing films. |
| `/search Avengers` | Search the catalog by English or Bengali title. |
| `/watchlist` | List your tracked films with removal buttons. |
| `/date dune-part-three YYYY-MM-DD`, `/date dune-part-three any` | Set or clear the preferred show date for one movie. |
| `/anydate dune-part-three on`, `/anydate dune-part-three off` | Enable or disable the general alert. Set a preferred date before disabling it. |
| `/addmovie avengers-doomsday`, `/removemovie avengers-doomsday` | Add or remove a film by slug or official URL. |
| `/status`, `/check` | Show the latest results or check the entire watchlist. |
| `/settings`, `/help` | Show current preferences or the command menu. |
| `/movie avengers-doomsday` | Put this film first and keep the other watched movies. |
| `/branches` | List the current branch names available for selection. |
| `/branches Bashundhara City, SKS Tower` | Replace the watched branches. |
| `/primary SKS Tower` | Show this watched branch first. |
| `/interval 1` | Change the schedule to every minute. Accepts 1–1440 minutes. |
| `/alerts off`, `/alerts on` | Mute or resume Telegram alerts. Email and scanning continue. |
| `/emails`, `/addemail me@example.com`, `/removeemail me@example.com` | Manage email recipients. |
| `/reset` | Replace the watchlist with the server's default film and restore default preferences. Keep recipients and notification history. |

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
