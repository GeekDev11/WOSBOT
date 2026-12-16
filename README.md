# WOSBOT

A modified, self-hosted Discord bot for **Whiteout Survival**, maintained in [GeekDev11/WOSBOT](https://github.com/GeekDev11/WOSBOT).

It includes alliance and member management, player syncing and history, events and reminders, attendance tracking, gift-code tools, and configurable Discord menus.

## Features requiring Frosty

Most WOSBOT features do not require a paid WhiteoutStats subscription. Features that use the WhiteoutStats API require a valid API key; the following implemented features specifically require a key associated with an active **Frosty** subscription.

| Feature | Location | Requirement |
| --- | --- | --- |
| Current SvS matchup and opponent | Intelligence → SvS Intelligence | Frosty |
| Live SvS preparation scores (overall and daily state totals) | Intelligence → SvS Intelligence | Frosty |
| SvS preparation score comparison | Intelligence → State Comparison → SvS Scores | Frosty |

Standard state scouting, state power comparisons, player profiles and alliance data do not require Frosty. Ordinary bot-managed event schedules, reminders, attendance and minister reservations do not require Frosty either.

Frosty also increases WhiteoutStats API limits from 60 to 360 requests per minute and from 5,000 to 30,000 per day, shared across all keys on the account. This is a capacity benefit, not a requirement for ordinary API features.

See the [WhiteoutStats API documentation](https://api.whiteoutstats.com/#docs) for subscription details. The API also offers Frosty-only state event calendars, global SvS matchup lists and individual/alliance SvS preparation point rankings; these are not listed above as implemented WOSBOT features.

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
