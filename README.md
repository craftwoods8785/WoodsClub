# WoodsClub — Luxury Discord Community Platform

WoodsClub is a Discord bot + Flask control center built around one shared database.

## Product rules
- Server configuration is website-first. Owners/admins configure WoodsClub systems from the dashboard.
- The economy is **global and user-based**, never reset per server.
- The Global Shop is **owner-only**. Only `OWNER_ID` can add, edit or remove items.
- Premium is **user-based**. Premium unlocks advanced Welcome/Leave Embed Studio controls.
- Global Leaderboard is separate from per-server XP Leaderboards.
- AI and Music are intentionally excluded.

## Dashboard modules
Welcome, Leave, Moderation, AutoMod, Security, Tickets, Suggestions, Polls, Announcements, Global Economy, Global Shop, Levels & XP, Global/Server Leaderboards, Giveaways, Custom Commands, Roles, Events, Birthdays, Reminders, Analytics and Audit Log.

## Local setup
```bash
cd /storage/emulated/0/WoodsClub
source ~/woodsclub-venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill `.env` with your Discord credentials. For local OAuth:
`DISCORD_REDIRECT_URI=http://127.0.0.1:5000/auth/callback`

Start website:
```bash
python -m flask --app website run --host 0.0.0.0 --port 5000
```

Start bot in another Termux session:
```bash
python -m bot.main
```

## Render
Web start command:
`gunicorn -b 0.0.0.0:$PORT website:app`

Use Render's PostgreSQL connection string for `DATABASE_URL`. Do not commit `.env`.
