# WoodsClub Lavalink node (Render)

This directory contains the separate audio-node deployment for WoodsClub. It does not modify the existing website or start a second Discord bot.

## Deployment model

- Render service type: **Web Service**
- Runtime: **Docker**
- Plan: **Free (testing only)**
- Lavalink: **4.2.2**
- YouTube source plugin: **1.18.2**
- Public connection: HTTPS/WSS with the Lavalink password required on every API/WebSocket request

A Free Render Web Service cannot receive Render private-network traffic. The WoodsClub bot (currently able to run outside Render, including Termux) therefore connects to the node's public Render URL over TLS. Do not expose the node without its generated password.

## Deploy from the repository

1. Push/merge this deployment configuration into the branch Render watches.
2. In Render, choose **New → Blueprint** and select this repository.
3. Review the Blueprint. It adds a separate service named `woodsclub-lavalink`; it does not replace the existing `woodsclub` website service.
4. Choose the **Free** instance for the Lavalink service.
5. Deploy and wait for the Docker build and Lavalink startup to complete.
6. Open the new service's **Settings** page and copy its actual public `onrender.com` URL. Do not assume the hostname if Render has assigned a suffix.
7. In the service's **Environment** page, obtain the generated `LAVALINK_SERVER_PASSWORD`. Keep it private.

The Blueprint generates a strong password automatically. Never put the password in Git, a Discord message, a screenshot, or a public issue.

## Bot connection settings (for the later Wavelink integration)

Set these only in the bot runtime's private environment (for example, the Termux `.env` file):

```env
LAVALINK_URI=https://YOUR-ACTUAL-SERVICE.onrender.com
LAVALINK_PASSWORD=THE_GENERATED_LAVALINK_SERVER_PASSWORD
```

Use the public HTTPS URL, without a trailing slash. Wavelink uses the secure WebSocket (WSS) endpoint through Render's TLS termination. The bot must use the same password generated for the Lavalink service.

The bot integration is intentionally a separate change: this deployment commit does not import Wavelink into the existing bot or alter its startup lifecycle.

## Verify the node

After the service is live, query the version endpoint with the password from a private terminal:

```bash
curl -H "Authorization: $LAVALINK_PASSWORD" \
  "https://YOUR-ACTUAL-SERVICE.onrender.com/version"
```

A successful response should identify Lavalink 4.2.2. Do not paste the Authorization header or password into logs or support messages.

## Free-plan limitations

- Free web services spin down after 15 minutes without inbound traffic and may take about a minute to wake.
- Render may restart a Free service at any time.
- Free services have limited CPU/RAM and monthly included instance hours.
- Music can pause or disconnect during sleep, restarts, deploys, or resource pressure. This is not a 24/7 hosting tier.
- A connected bot's WebSocket heartbeat traffic normally keeps the service active, but it does not prevent Render from restarting it or guarantee uninterrupted playback.
- The Free service is publicly reachable; password authentication is mandatory. Use a long, unique generated password and rotate it if exposed.

## Scope of this deployment phase

This is the Lavalink infrastructure only. The following belong to the next bot-integration phase: Wavelink connection lifecycle, slash commands, per-guild queues, player embeds/buttons, DJ permissions, vote-skip, autoplay, playlists, persistent 24/7 preferences, and reconnection/recovery behavior.

YouTube and SoundCloud availability depends on their upstream services and plugin compatibility; no source provider can be guaranteed to work indefinitely. Spotify links require a separate source resolver/plugin such as LavaSrc and do not mean Spotify audio is streamed directly from Spotify.
