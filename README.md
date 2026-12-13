# WoodsClub — Discord Bot

WoodsClub is a **Discord bot project**. The project currently focuses on bot features and is run from Android using Termux. The mobile app and website/dashboard are discontinued and are not part of the current project.

## Features

- **RPG system** — character progression, levels, equipment, inventory, and economy.
- **Global boss event** — a shared multi-round boss event across the bot's servers.
- **Global economy and shop** — WoodsClub Coins (WC), balances, purchases, and inventory.
- **Fun actions** — use the `wc` prefix for actions such as `wc kiss @user`, `wc hug @user`, and `wc slap @user`.
- **Invite tracking** — `/invites` and `/invites-reset`, including valid, fake, rejoin, and left counts.
- **Giveaways** — create giveaways and let members enter through a button.
- **Polls** — create polls with interactive voting buttons.
- **Global chat levels** — shared chat XP, ranks, and leaderboard.
- **Welcome messages** — configured for the WoodsClub and Sword MC servers only.
- **AI chat** — optional AI replies in the configured Discord channel.
- **Moderation and utility commands** — server-management and bot utility features.

Commands and features may evolve as the bot is updated.

## Runtime and storage

- **Platform:** Android + Termux
- **Python:** virtual environment recommended
- **Database:** local SQLite database at `data/woodsclub.db`
- **Additional local data:** JSON files in `data/` for features such as giveaways and invite tracking
- **Hosting:** the bot runs while Termux is active; the phone must stay powered on and connected to the internet.

The app and website are not required to run WoodsClub.

## Android / Termux setup

Clone or open the repository, then run:

```bash
cd /storage/emulated/0/WoodsClub
pkg update && pkg upgrade -y
pkg install python git -y
python -m venv ~/woodsclub-venv
source ~/woodsclub-venv/bin/activate
pip install -r requirements.txt
```

If Git reports a dubious ownership warning for the shared-storage repository, mark this project directory as safe:

```bash
git config --global --add safe.directory /storage/emulated/0/WoodsClub
```

## Configuration

Create a `.env` file in the repository root. At minimum, set your Discord bot token:

```env
DISCORD_TOKEN=YOUR_BOT_TOKEN
OWNER_ID=YOUR_DISCORD_USER_ID
LOG_LEVEL=INFO
```

If you use the optional AI chat feature, configure the AI provider key required by the current bot configuration:

```env
GROQ_API_KEY=YOUR_GROQ_API_KEY
```

Never commit your `.env` file or share bot tokens and API keys. Keep a private backup of your configuration before reinstalling Termux.

## Start the bot

Activate the virtual environment and launch the bot:

```bash
cd /storage/emulated/0/WoodsClub
source ~/woodsclub-venv/bin/activate
python -m bot.main
```

To update the `phone-only` branch before starting:

```bash
git pull origin phone-only
```

## Discord Developer Portal

1. Enable **Server Members Intent** for member-join welcomes and invite/member tracking.
2. Enable **Message Content Intent** for prefix commands and message-based features.
3. Invite the bot with the `bot` and `applications.commands` scopes.
4. Grant only the permissions needed by the enabled features. Invite tracking requires **Manage Server** so the bot can inspect invite usage.
5. Make sure the bot can send messages and embed links in the configured welcome channels.

Welcome messages are configured for these servers:

| Server | Welcome channel ID |
| --- | --- |
| WoodsClub | `1520004865814822982` |
| Sword MC | `1573268523743182952` |

## Backups and reliability

Back up the `data/` directory regularly. It contains the local SQLite database and feature data. Back up your `.env` file separately and keep it private.

For more reliable operation, set Termux battery usage to **Unrestricted**. The bot stops if Android terminates Termux or the phone loses its internet connection.

---

**WoodsClub** · Made by Himanshu
