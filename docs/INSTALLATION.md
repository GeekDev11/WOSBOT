# Installing WOSBOT

WOSBOT is a self-hosted Discord bot for Whiteout Survival. Each installation uses your own Discord bot account and persistent data.

## Requirements

- Python 3.12 with pip, a writable working directory and internet access to GitHub, Discord and package repositories.
- A Discord server where you can authorize a bot.
- A bot token from the [Discord Developer Portal](https://discord.com/developers/applications).
- Persistent storage for the `db/` directory and private configuration.

## 1. Create and invite your Discord bot

Complete these steps before choosing a hosting method.

1. Open the [Discord Developer Portal](https://discord.com/developers/applications), sign in and click **New Application**.
2. Enter your preferred bot name, accept Discord's developer terms and click **Create**.
3. Open the **Bot** tab, click **Reset Token** and confirm if prompted. Resetting an existing token invalidates the old one.
4. Click **Copy** and save your token securely. Never share it in screenshots, Discord messages, public logs or GitHub. Reset it immediately if exposed.
5. Scroll down to **Privileged Gateway Intents**. Enable **Server Members Intent** and **Message Content Intent**, then click **Save Changes**. Presence Intent is optional: the current WOSBOT startup does not explicitly request it. Discord may require approval for privileged intents on larger verified bots.
6. Open **OAuth2 → URL Generator**, or use **Installation → Guild Install** if your portal uses the newer layout. Select the `bot` and `applications.commands` scopes.
7. Select the permissions needed by your features, such as viewing channels, sending messages, embedding links, attaching files, reading message history, managing channels and managing roles. For a private server where you own and trust the installation, **Administrator** is an optional broad-permission setup. It grants extensive access and bypasses channel permission restrictions. A complete minimum-permissions configuration has not been verified for every feature.
8. Copy the generated invite or installation link, open it in your browser, select your server and authorize the bot. You must have permission to add applications to the server. The bot remains offline until you start it on your host.

### Bot token configuration

The `bot_token.txt` file is not included in the GitHub source and is excluded by `.gitignore`. Each user supplies their own token:

- **Hosting secret (recommended):** set the secret environment variable `BOT_TOKEN`.
- **Manual file:** create a plain text file named exactly `bot_token.txt` beside `main.py`. Paste only your token, without quotes or extra text.
- **Interactive startup:** if neither is configured, enter the token when prompted. WOSBOT saves a nonempty token to `bot_token.txt`. This method is not suitable for unattended hosting.

Example directory after installation:

```text
wosbot/
├── main.py
├── requirements.txt
├── bot_token.txt    # Created locally if using the file method
├── cogs/
└── db/
```

The environment variable takes priority over the file. Normal updates preserve the token file. On Wispbyte or other hosted services, configure the secret or create the file before starting. Never upload your private token to GitHub.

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

### Hosted Python services

Choose a hosting provider that supports Python 3.12 and persistent storage:

| Hosting provider | Notes |
| --- | --- |
| [Wispbyte](https://wispbyte.com/) | Python hosting option. |
| [Bot-Hosting.net](https://bot-hosting.net/) | Python and Discord bot hosting with free and paid plans. Check memory, storage and renewal limits; the free tier may be too limited for WOSBOT. |
| [Ikketim.nl](https://ikketim.nl/) | Offers dedicated WOS/KS bot hosting. Free hosting is subject to bot approval; confirm WOSBOT compatibility with the provider. |

These are third-party hosting options, not official WOSBOT partners. Plans and requirements can change. Fresh installations on Bot-Hosting.net and Ikketim.nl have not been independently tested.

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
