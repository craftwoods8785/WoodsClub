# WoodsClub — Discord Bot

WoodsClub is now configured as a **Discord-only, database-free bot** for Android/Termux hosting.

## Included in the phone runtime

- Global slash commands
- Minigames: `/coinflip`, `/rps`, `/roll`, `/8ball`, `/guess`
- Moderation: `/ban`, `/kick`, `/timeout`, `/purge`, `/lock`, `/unlock`
- Giveaways: `/giveaway` with persistent local JSON entries and automatic ending
- Utility: `/ping`

There are no welcome/leave messages, website startup, OAuth dashboard, or database connection in the active phone bot entry point. Giveaway state is stored locally in `data/phone_giveaways.json`.

## Android / Termux setup

```bash
cd /storage/emulated/0/WoodsClub
python -m venv ~/woodsclub-venv
source ~/woodsclub-venv/bin/activate
pip install -r requirements.txt
```

Create or edit `.env` in the repository root and set:

```env
DISCORD_TOKEN=YOUR_BOT_TOKEN
LOG_LEVEL=INFO
```

Start the bot:

```bash
python -m bot.main
```

The default `bot.main` entry point now launches the database-free phone runtime. It can also be started directly with `python -m bot.phone_main`.

## Discord Developer Portal

Invite with the `bot` and `applications.commands` scopes. Grant the moderation permissions you intend WoodsClub to use. Slash commands sync globally at startup; Discord may take time to display them.

## Termux reliability

Set Termux battery usage to Unrestricted. Use Termux:Boot if you want startup after a device reboot. The phone must remain powered on and connected to the internet.

## Storage

Giveaway records are local to this phone. Back up `data/phone_giveaways.json` to preserve active giveaway entries when moving devices or reinstalling Termux.

---

**WoodsClub** · Made by Himanshu
