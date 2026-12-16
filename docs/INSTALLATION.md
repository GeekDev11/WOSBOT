# Installing WOSBOT

WOSBOT is a self-hosted Discord bot for Whiteout Survival. Each installation uses your own Discord bot account and persistent data.

## Requirements

- Python 3.12 with pip, a writable working directory and internet access to GitHub, Discord and package repositories.
- A Discord server where you can authorize a bot.
- A bot token from the [Discord Developer Portal](https://discord.com/developers/applications).
- Persistent storage for the `db/` directory and private configuration.

## 1. Create your Discord bot

Create an application in the Developer Portal, open its Bot settings and obtain its token. Keep the token private. Configure the bot's installation/invite settings for your server, including bot and application commands scopes, and grant the permissions required by the features you use. Enable privileged gateway intents if required by the running bot or indicated by its startup errors. Never post your token in Discord, GitHub issues or public logs.

## 2. Install on Linux or a compatible Python host

Use a new, empty working directory for a fresh installation. Do not run these download commands over an existing installation.

```bash
mkdir -p wosbot
cd wosbot
curl -fL https://raw.githubusercontent.com/GeekDev11/WOSBOT/modified/main.py -o main.py
python3 main.py --autoupdate
```

The bootstrap checks the latest approved GitHub release, resolves its tag to a commit and verifies that commit belongs to the `modified` branch. It downloads and extracts the approved archive when core bot files are missing, then restarts and checks dependencies.

For an interactive terminal, the bot can prompt for your token. For unattended hosting, set the secret environment variable `BOT_TOKEN` before starting, or create a private `bot_token.txt` containing only the token in the working directory. The environment variable takes priority.

If dependencies need manual installation after the files have been downloaded:

```bash
python3 -m pip install -r requirements.txt
```

Wait for the startup log to confirm successful Discord login. Invite the bot to your server and use its setup menus to configure the features you need.

### Alternative: download a complete release

Open [GitHub Releases](https://github.com/GeekDev11/WOSBOT/releases), choose the latest stable approved 2.3 release, download its source ZIP and extract it into a new directory. Configure the token, install the requirements and start with `python3 main.py --autoupdate`. Do not use the development branch ZIP as a substitute for an approved release.

### Hosted Python services (including Wispbyte)

Select a Python 3.12 environment. Upload the bootstrap `main.py` into an empty persistent working directory (or use the complete release method). Set the startup command to `python3 main.py --autoupdate`. Configure `BOT_TOKEN` through the host's secret settings if available; otherwise use a private token file. Ensure the host preserves files across restarts, permits dependency installation and outbound network requests. Hosting panel labels vary. This is a general configuration guide, not a verified host-specific installation template.

### Windows

Install Python 3.12 and download a complete approved release into a new folder. Open PowerShell in that folder, configure the token privately and run:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 main.py --autoupdate
```

The Windows bootstrap may exit after downloading files; start it again if needed. Restart behavior varies by host. A dedicated Docker installation is not documented here; use a compatible Python environment.

## 3. Updates

The update channel is `modified`. Ordinary commits are not releases. The release workflow requires an explicitly approved push (commit message containing `[publish-approved]`) and successful regression jobs before publishing. The bot checks the latest approved release, not the development branch head.

Use **Check for Updates** in the bot operations menu, then **Update & Restart** when offered. Global Admin access is required. With `--autoupdate`, the bot checks and installs eligible updates on startup; it does not restart on every Git push.

See [update documentation](WOSBOT_UPDATES.md) for the release mechanism.

## 4. Protect your data and migrate carefully

Before updates or moving hosts, stop the bot and make an off-host backup of the entire `db/` directory, token/configuration files and current application/version files. Keep secrets private. The normal updater excludes persistent data such as `db/`, `bot_token.txt`, `.env` and `.env.local` from application replacement and attempts application rollback if startup fails. It is not a complete database rollback.

For an existing WOSBOT installation, prefer its normal updater rather than the fresh bootstrap. The versioning code supports legacy WOSBOT 2.2 versions upgrading to approved 2.3 releases. For installations of the original Whiteout Project bot or other forks, compatibility is not guaranteed: test a copy of the data in a separate environment first, and never run two production instances against the same database. Do not delete the original installation until the migration has been verified.

## 5. Troubleshooting

| Problem | What to check |
| --- | --- |
| No approved release available | Check GitHub Releases; do not install an untested branch snapshot as a workaround. |
| Missing modules or package errors | Check Python 3.12, network access, pip and requirements.txt. |
| Invalid token or login failure | Check BOT_TOKEN or bot_token.txt and the Discord Developer Portal. |
| No update available | Check the installed version and whether a newer stable release was published. |
| Update fails or startup loops | Stop the process, preserve logs and backups, and investigate before retrying. |
| Missing commands or permissions | Check the bot's invite scopes, intents and server permissions. |

Report problems via [GitHub Issues](https://github.com/GeekDev11/WOSBOT/issues). Include the version, hosting environment and relevant redacted logs.
