# WOSBOT

A modified, self-hosted Discord bot for **Whiteout Survival**, maintained in [GeekDev11/WOSBOT](https://github.com/GeekDev11/WOSBOT).

It includes alliance and member management, player syncing and history, events and reminders, attendance tracking, gift-code tools, and configurable Discord menus.

## Quick start

WOSBOT runs on Python 3.12. The maintained release and default branch is **`modified`**.

For a fresh installation on Linux or a compatible Python host, create an empty working directory:

```bash
mkdir -p wosbot
cd wosbot
curl -fL https://raw.githubusercontent.com/GeekDev11/WOSBOT/modified/main.py -o main.py
python3 main.py --autoupdate
```

The bootstrap downloads the latest approved release. Configure your own Discord bot token using the private `BOT_TOKEN` environment variable or `bot_token.txt`. Keep your persistent `db/` directory and secrets backed up.

## Documentation

| Guide | Contents |
| --- | --- |
| [Installation guide](docs/INSTALLATION.md) | Discord setup, Linux, hosted Python services, Windows, token setup, migration and troubleshooting |
| [Updates and releases](docs/WOSBOT_UPDATES.md) | Approved release channel, automatic updates, backup precautions and recovery limitations |
| [Stable releases](https://github.com/GeekDev11/WOSBOT/releases) | Published versions and source downloads |

Existing users should use **Check for Updates → Update & Restart**, not the fresh-install commands.

## Issues and contributions

Report bugs or suggest improvements via [GitHub Issues](https://github.com/GeekDev11/WOSBOT/issues).

## Acknowledgment

This fork is based on the open-source [Whiteout Project bot](https://github.com/whiteout-project/bot). Original authorship and license notices remain credited in the repository's [LICENSE](LICENSE).
