# WoodsClub Lavalink

This folder contains the separate Lavalink 4.2.2 audio service used by WoodsClub Music.

## Deploy on Render

Create a new Web Service from the same craftwoods8785/WoodsClub repository:

1. Select Docker as the runtime.
2. Set the Root Directory to lavalink.
3. Set the Dockerfile path to ./Dockerfile (relative to that root directory).
4. Set the health-check path to /version.
5. Add environment variables:
   - PORT=2333
   - LAVALINK_SERVER_PASSWORD = a long random secret (do not commit it).
   - JAVA_TOOL_OPTIONS=-Xms64M -Xmx256M -XX:MaxDirectMemorySize=64M -XX:MaxMetaspaceSize=128M
6. Deploy and wait for the Lavalink ready message in the service logs.

The root-level lavalink-render.yaml is a reference Blueprint if preferred. Do not replace the existing website service configuration.

## Configure the WoodsClub bot

After the Lavalink service is live, add these variables to the environment where the Discord bot runs (Termux):

- WAVELINK_URI=https://YOUR-LAVALINK-SERVICE.onrender.com
- WAVELINK_PASSWORD = exactly the same value as LAVALINK_SERVER_PASSWORD on Render.

Restart the bot after setting them. Keep both passwords private. Never paste them into Discord or commit them to GitHub.

## Notes

- Lavalink handles audio loading and processing; the phone-hosted bot handles Discord commands and voice state.
- Music queues are in memory and do not need a separate database.
- Render Free may sleep, restart, or run out of resources. External uptime pings do not guarantee that a free service stays awake.
- YouTube playback uses the Lavalink YouTube plugin. YouTube may change or restrict playback, so source availability is not guaranteed.
