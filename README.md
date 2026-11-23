# 🌲 WoodsClub — Discord Bot + Web Command Center

WoodsClub is a luxury Discord community platform combining a powerful Discord bot with a website-first management dashboard and one shared database.

## ✨ Product experience

- 🌐 Premium cinematic web dashboard
- 🤖 Powerful Discord bot with 50+ commands and growing
- 🎫 Advanced Ticket Studio
- 🛡️ Moderation, AutoMod and security
- 🤖 FRIDAY AI for Premium users
- 💰 Global economy, shop and inventory
- 🏆 Global + server progression and leaderboards
- ⚡ Premium Custom Commands
- 👋 Welcome & Leave systems
- 🎁 Giveaways, polls and suggestions
- 📊 Analytics and audit history
- 📚 Public documentation
- 🚀 Guided first-time setup
- 🛡️ Support / bug report / report / feature request center
- 📡 Public live system status
- 💎 Dedicated Premium experience

## 🔗 Public pages

- Website: https://woodsclub-ugtl.onrender.com
- Documentation: https://woodsclub-ugtl.onrender.com/docs
- Quick Setup: https://woodsclub-ugtl.onrender.com/setup
- System Status: https://woodsclub-ugtl.onrender.com/status
- Support Center: https://woodsclub-ugtl.onrender.com/support
- Official Discord: https://discord.gg/mXhtdxzkJ8

## 🧭 First-time setup

When WoodsClub joins a new server, it automatically sends a polished onboarding card with links to the dashboard, documentation, support center and system status.

Existing servers can run:

```
/setup
```

The website also provides a guided Quick Setup page.

## 📚 Documentation

The public documentation covers:

- Getting Started
- Ticket System
- FRIDAY AI
- Premium
- Commands
- Troubleshooting

## 🛡️ Support Center

Logged-in users can submit:

- Support requests
- Bug reports
- Reports
- Feature requests

Requests are stored in PostgreSQL and can be managed from the owner Support Inbox. Optionally, configure `SUPPORT_CHANNEL_ID` to post new requests into the official Discord support channel.

## 📡 Status monitoring

The bot writes a heartbeat to PostgreSQL every 30 seconds. The public Status page uses that heartbeat to show:

- Discord Bot
- Website
- Database
- FRIDAY AI
- Server count
- Member count
- Gateway latency
- Runtime version

A stale bot heartbeat is automatically shown as unavailable.

## 💎 Premium

Premium is user-based rather than server-based. Premium configuration is retained after expiry while Premium-only systems automatically turn off until the account is renewed.

Premium includes advanced Ticket Studio controls, FRIDAY AI, advanced embeds, support workflows, transcripts and Premium Custom Commands.

## 🗄️ Database

The website and Android/Termux bot use the same PostgreSQL database.

SQLAlchemy creates new tables automatically on startup. Existing WoodsClub databases also receive lightweight compatibility migrations for newly added columns.

## 📱 Local setup

```bash
cd /storage/emulated/0/WoodsClub
source ~/woodsclub-venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in the Discord, PostgreSQL, session and optional AI/support settings.

Start the website:

```bash
python -m flask --app website run --host 0.0.0.0 --port 5000
```

Start the bot in another Termux session:

```bash
python -m bot.main
```

## ☁️ Render

Web start command:

```
gunicorn -b 0.0.0.0:$PORT website:app
```

Use the Render PostgreSQL connection string for the website's `DATABASE_URL`. The bot should use the external PostgreSQL connection string when running from Termux.

Never commit `.env`.

---

**WoodsClub**  
Build • Connect • Grow  
Made by Himanshu


## WoodsClub Mobile App

The repository now includes a production-oriented Flutter client in `mobile_app/`.

### Mobile authentication
Discord OAuth is completed in the system browser. WoodsClub uses a short-lived one-time exchange code and then issues an opaque mobile session token; the Discord client secret and bot token are never shipped inside the app.

Register this redirect in the Discord Developer Portal:

`https://woodsclub-ugtl.onrender.com/api/v1/mobile/auth/callback`

### Mobile notifications
The app registers its Firebase Cloud Messaging device token with the WoodsClub API. The owner panel provides separate **All**, **Premium**, and **Free** notification audiences plus an in-app Notification Center.

Daily automation:
- Premium users within the final 5 days receive a daily rotating expiry reminder.
- Free users receive a daily rotating Premium-discovery message.
- Automated notifications are deduplicated per user/day.
- Owner-created notifications are persisted in PostgreSQL and can also be pushed through FCM.

Configure push notifications securely:

- In Render, set `FIREBASE_SERVICE_ACCOUNT_JSON` to the Firebase service-account JSON for the same Firebase project used by the Android app. Keep it only as a private environment variable; never commit it.
- In GitHub repository Actions secrets, set `FIREBASE_ANDROID_CONFIG_B64` to the Base64-encoded contents of Firebase's Android `google-services.json`. This is used only during the APK build. The workflow already expects this secret.
- The backend uses authenticated device tokens and database-selected audiences for All/Premium/Free notifications. It deliberately does not use publicly subscribable FCM topics for audience targeting.

Create a Render Cron Job with:

`python -m scripts.notification_cron`

Run it once daily with the same environment variables as the website. The existing in-app notification center remains the durable notification history; Firebase push delivery is an additional channel.

