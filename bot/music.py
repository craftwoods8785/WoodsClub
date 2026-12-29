from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import aiohttp
from urllib.parse import urlparse
import random
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque

import discord
import wavelink
from discord import app_commands
from discord.ext import commands
from database.core import SessionLocal
from database.models import MusicPlaylist, MusicPlaylistTrack, PremiumUser
from datetime import datetime, timezone

log = logging.getLogger("woodsclub.music")


def _user_has_premium(user_id: int) -> bool:
    try:
        with SessionLocal() as db:
            row = db.get(PremiumUser, int(user_id))
            if not row or not row.expires_at:
                return False
            expiry = row.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            return expiry > datetime.now(timezone.utc)
    except Exception:
        log.exception("Premium lookup failed for music playlist user=%s", user_id)
        return False



def _duration(milliseconds: int | None) -> str:
    if milliseconds is None:
        return "LIVE"
    seconds = max(0, int(milliseconds // 1000))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class MusicControls(discord.ui.View):
    def __init__(self, cog: "MusicCog", guild_id: int, track=None, requester_id: int | None = None):
        super().__init__(timeout=900)
        self.cog = cog
        self.guild_id = int(guild_id)
        self.track = track
        self.requester_id = int(requester_id) if requester_id is not None else None
        self.add_track.disabled = track is None

    async def _get_player(self, interaction: discord.Interaction):
        if not interaction.guild or interaction.guild.id != self.guild_id:
            await interaction.response.send_message("These controls belong to another server.", ephemeral=True)
            return None
        player = self.cog.get_player(interaction.guild)
        if not player:
            await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
            return None
        voice = getattr(interaction.user, "voice", None)
        if not voice or not voice.channel or voice.channel.id != player.channel.id:
            await interaction.response.send_message("Join the same voice channel as WoodsClub to use music controls.", ephemeral=True)
            return None
        return player

    @discord.ui.button(label="Pause / Resume", emoji="⏯️", style=discord.ButtonStyle.primary)
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self._get_player(interaction)
        if not player:
            return
        new_paused = not player.paused
        await player.pause(new_paused)
        await interaction.response.send_message("Music paused." if new_paused else "Music resumed.", ephemeral=True)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self._get_player(interaction)
        if not player:
            return
        await player.skip()
        await interaction.response.send_message("Skipped the current track. The next queued song will start automatically.", ephemeral=True)

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger)
    async def stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self._get_player(interaction)
        if not player:
            return
        self.cog.queues[self.guild_id].clear()
        self.cog.cancel_idle_disconnect(self.guild_id)
        self.cog.loop_modes[self.guild_id] = "off"
        self.cog.active_playlist_tracks.pop(self.guild_id, None)
        self.cog.autoplay_enabled[self.guild_id] = False
        player.autoplay = wavelink.AutoPlayMode.disabled
        await player.stop()
        staying = self.guild_id in self.cog.twenty_four_seven
        if not staying:
            await player.disconnect()
        await interaction.response.send_message(
            "Music stopped and the queue was cleared."
            + (" 24/7 mode keeps me connected." if staying else " WoodsClub left the voice channel."),
            ephemeral=True,
        )

    @discord.ui.button(label="Add to my Playlist", emoji="➕", style=discord.ButtonStyle.secondary)
    async def add_track(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.track is None or self.requester_id is None:
            return await interaction.response.send_message("This song cannot be saved from this message.", ephemeral=True)
        if interaction.user.id != self.requester_id:
            return await interaction.response.send_message("Only the user who requested this song can save it.", ephemeral=True)
        if not _user_has_premium(interaction.user.id):
            return await interaction.response.send_message("Personal playlists are a Premium feature.", ephemeral=True)
        with SessionLocal() as db:
            playlists = db.query(MusicPlaylist).filter_by(user_id=interaction.user.id).order_by(MusicPlaylist.created_at, MusicPlaylist.id).all()
        if not playlists:
            return await interaction.response.send_message("You don't have any Playlist. Create one with **/playlist create** first.", ephemeral=True)
        track_data = {
            "title": str(getattr(self.track, "title", "Unknown track")),
            "uri": str(getattr(self.track, "uri", "") or ""),
            "author": str(getattr(self.track, "author", "") or ""),
            "length": int(getattr(self.track, "length", 0) or 0),
        }
        if not track_data["uri"]:
            return await interaction.response.send_message("This track has no reusable source URL and cannot be saved.", ephemeral=True)
        picker = discord.ui.View(timeout=180)
        picker.add_item(PlaylistPicker(self.cog, interaction.user.id, track_data, playlists))
        await interaction.response.send_message("Choose where to save this song:", view=picker, ephemeral=True)


class PlaylistPicker(discord.ui.Select):
    def __init__(self, cog: "MusicCog", owner_id: int, track_data: dict, playlists: list[MusicPlaylist]):
        self.cog = cog
        self.owner_id = int(owner_id)
        self.track_data = track_data
        options = [
            discord.SelectOption(label=row.name[:100], value=str(row.id), description=f"Playlist • {row.id}")
            for row in playlists[:2]
        ]
        super().__init__(placeholder="Choose your playlist", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("This playlist picker belongs to another user.", ephemeral=True)
        if not _user_has_premium(interaction.user.id):
            return await interaction.response.send_message("Premium is required to save songs to personal playlists.", ephemeral=True)
        with SessionLocal() as db:
            playlist = db.query(MusicPlaylist).filter_by(id=int(self.values[0]), user_id=interaction.user.id).first()
            if not playlist:
                return await interaction.response.send_message("That playlist no longer exists.", ephemeral=True)
            count = db.query(MusicPlaylistTrack).filter_by(playlist_id=playlist.id).count()
            if count >= 100:
                return await interaction.response.send_message("This playlist already has the maximum of 100 songs.", ephemeral=True)
            db.add(MusicPlaylistTrack(
                playlist_id=playlist.id,
                title=self.track_data["title"][:300],
                uri=self.track_data["uri"][:1000],
                author=self.track_data["author"][:300],
                length=max(0, int(self.track_data["length"] or 0)),
                position=count,
            ))
            db.commit()
            name = playlist.name
        await interaction.response.send_message(f"✅ Added **{self.track_data['title'][:150]}** to **{name}**.", ephemeral=True)


class MusicCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.MAX_QUEUE_SIZE = 100
        self.queues: dict[int, Deque[wavelink.Playable]] = defaultdict(deque)
        self.loop_modes: dict[int, str] = defaultdict(lambda: "off")
        self.active_playlist_tracks: dict[int, list[wavelink.Playable]] = {}
        self.autoplay_enabled: dict[int, bool] = defaultdict(bool)
        self.locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.idle_tasks: dict[int, asyncio.Task] = {}
        self._247_file = Path(__file__).resolve().parent.parent / "data" / "music_247.json"
        self.twenty_four_seven: dict[int, int] = self._load_247_settings()
        self._restore_task: asyncio.Task | None = None
        self._247_reconnect_tasks: dict[int, asyncio.Task] = {}
        self._voice_connection_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._247_monitor_task: asyncio.Task | None = None
        self.track_watchdogs: dict[int, asyncio.Task] = {}
        self._node_recovery: dict[int, dict] = {}

    def cog_unload(self) -> None:
        for task in list(self._247_reconnect_tasks.values()):
            task.cancel()
        self._247_reconnect_tasks.clear()
        for task in (self._restore_task, self._247_monitor_task):
            if task and not task.done():
                task.cancel()

    def _load_247_settings(self) -> dict[int, int]:
        try:
            raw = json.loads(self._247_file.read_text(encoding="utf-8"))
            return {int(guild_id): int(channel_id) for guild_id, channel_id in raw.items()}
        except FileNotFoundError:
            return {}
        except Exception:
            log.exception("Could not load saved 24/7 music settings")
            return {}

    def _save_247_settings(self) -> bool:
        temporary_file = self._247_file.with_suffix(".json.tmp")
        try:
            self._247_file.parent.mkdir(parents=True, exist_ok=True)
            data = {str(guild_id): channel_id for guild_id, channel_id in self.twenty_four_seven.items()}
            temporary_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
            temporary_file.replace(self._247_file)
            return True
        except Exception:
            log.exception("Could not save 24/7 music settings")
            try:
                temporary_file.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove temporary 24/7 settings file")
            return False

    @staticmethod
    def get_player(guild: discord.Guild) -> wavelink.Player | None:
        player = guild.voice_client
        return player if isinstance(player, wavelink.Player) else None

    async def _connect_member_channel(self, interaction: discord.Interaction) -> wavelink.Player:
        if not interaction.guild:
            raise RuntimeError("Music commands can only be used in a server.")
        voice = getattr(interaction.user, "voice", None)
        if not voice or not voice.channel:
            raise RuntimeError("Join a voice channel first.")

        guild = interaction.guild
        guild_id = guild.id
        member_channel = voice.channel
        fixed_channel_id = self.twenty_four_seven.get(guild_id)
        if fixed_channel_id:
            channel = guild.get_channel(fixed_channel_id)
            if channel is None:
                channel = await self.bot.fetch_channel(fixed_channel_id)
            if member_channel.id != fixed_channel_id:
                raise RuntimeError(f"Join **{channel.name}** to use WoodsClub music. I'm permanently connected there.")
        else:
            channel = member_channel

        # /play and the 24/7 watchdog must never create or tear down Discord
        # voice sessions at the same time. They share one per-guild lock.
        async with self._voice_connection_locks[guild_id]:
            player = self.get_player(guild)
            me = guild.me
            voice_channel = me.voice.channel if me and me.voice else None
            player_ok = bool(
                player and player.connected and player.channel
                and player.channel.id == channel.id
                and voice_channel and voice_channel.id == channel.id
            )
            if player_ok:
                if isinstance(channel, discord.StageChannel) and me.voice and me.voice.suppress:
                    try:
                        await me.edit(suppress=False)
                        log.info("Requested Stage speaker status for music playback guild=%s channel=%s", guild_id, channel.id)
                    except discord.Forbidden as exc:
                        log.error("Cannot unsuppress WoodsClub in Stage Channel; grant Mute Members / Stage moderator permission guild=%s channel=%s", guild_id, channel.id)
                        raise RuntimeError("I'm connected to the Stage as an audience member, so I cannot play audio. Give WoodsClub the **Mute Members** permission (or make it a Stage moderator), then try /play again.") from exc
                return player

            if player is not None:
                try:
                    await player.disconnect(force=True)
                except TypeError:
                    await player.disconnect()
                except Exception:
                    log.warning("Could not clean up stale voice player before reconnect guild=%s", guild_id, exc_info=True)

            log.info("Connecting music voice session guild=%s channel=%s", guild_id, channel.id)
            player = await channel.connect(cls=wavelink.Player, self_deaf=True, timeout=60)

            # Do not return a half-created Wavelink player if Discord did not
            # retain the bot's voice state in the requested channel.
            me = guild.me
            voice_channel = me.voice.channel if me and me.voice else None
            if not player.connected or not player.channel or player.channel.id != channel.id or not voice_channel or voice_channel.id != channel.id:
                try:
                    await player.disconnect(force=True)
                except Exception:
                    log.debug("Cleanup after incomplete voice connection failed guild=%s", guild_id, exc_info=True)
                raise RuntimeError("Discord did not complete the voice connection. Please try /play again in a few seconds.")

            # Stage channels admit bots as suppressed audience members by default.
            # They can join successfully and Lavalink can accept a track, but no
            # audio is audible until the bot is an unsuppressed speaker.
            if isinstance(channel, discord.StageChannel) and me.voice and me.voice.suppress:
                try:
                    await me.edit(suppress=False)
                    log.info("Requested Stage speaker status for music playback guild=%s channel=%s", guild_id, channel.id)
                except discord.Forbidden as exc:
                    log.error("Cannot unsuppress WoodsClub in Stage Channel; grant Mute Members / Stage moderator permission guild=%s channel=%s", guild_id, channel.id)
                    try:
                        await player.disconnect(force=True)
                    except Exception:
                        log.debug("Could not disconnect suppressed Stage player guild=%s", guild_id, exc_info=True)
                    raise RuntimeError("I'm connected to the Stage as an audience member, so I cannot play audio. Give WoodsClub the **Mute Members** permission (or make it a Stage moderator), then try /play again.") from exc
            return player

    async def _require_player(self, interaction: discord.Interaction) -> wavelink.Player:
        if not interaction.guild:
            raise RuntimeError("This command can only be used in a server.")
        player = self.get_player(interaction.guild)
        if player is None or not player.connected:
            raise RuntimeError("I'm not connected to a voice channel. Use /play first.")
        voice = getattr(interaction.user, "voice", None)
        if not voice or not voice.channel or voice.channel.id != player.channel.id:
            raise RuntimeError("Join my voice channel to control the music.")
        return player

    def cancel_idle_disconnect(self, guild_id: int) -> None:
        task = self.idle_tasks.pop(guild_id, None)
        if task and not task.done():
            task.cancel()

    def schedule_idle_disconnect(self, guild_id: int, player: wavelink.Player) -> None:
        self.cancel_idle_disconnect(guild_id)

        async def leave_when_idle():
            try:
                # Short grace period lets someone add another song after the queue ends.
                await asyncio.sleep(30)
                async with self.locks[guild_id]:
                    if (
                        self.get_player(player.guild) is player
                        and not self.queues[guild_id]
                        and not player.playing
                        and not player.paused
                        and not self.autoplay_enabled[guild_id]
                        and guild_id not in self.twenty_four_seven
                    ):
                        log.info("Music queue empty; disconnecting from voice guild=%s", guild_id)
                        await player.disconnect()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Idle voice disconnect failed guild=%s", guild_id)
            finally:
                current = self.idle_tasks.get(guild_id)
                if current is asyncio.current_task():
                    self.idle_tasks.pop(guild_id, None)

        self.idle_tasks[guild_id] = asyncio.create_task(
            leave_when_idle(), name=f"woodsclub-music-idle-{guild_id}"
        )

    def cancel_track_watchdog(self, guild_id: int) -> None:
        task = self.track_watchdogs.pop(guild_id, None)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _watch_track(self, player: wavelink.Player, track: wavelink.Playable) -> None:
        """
        Recover only when Lavalink has genuinely stopped reporting playback.
        Position updates are not reliable on every Lavalink/source combination,
        so a flat position or a duration mismatch must never skip a song.
        """
        guild_id = player.guild.id
        stopped_since = None
        try:
            while self.get_player(player.guild) is player and player.current == track:
                await asyncio.sleep(10)
                if self.get_player(player.guild) is not player or player.current != track:
                    return
                if player.paused:
                    stopped_since = None
                    continue

                # A song may report a frozen/zero position while audio is still
                # playing. Do not use position as proof that playback is stuck.
                if player.playing:
                    stopped_since = None
                    continue

                now = time.monotonic()
                if stopped_since is None:
                    stopped_since = now
                    continue
                if now - stopped_since < 30:
                    continue

                async with self.locks[guild_id]:
                    if (
                        self.get_player(player.guild) is not player
                        or player.current != track
                        or player.paused
                        or player.playing
                    ):
                        return

                    mode = self.loop_modes[guild_id]
                    if mode == "track":
                        try:
                            log.warning("Playback became inactive; retrying current track guild=%s title=%r", guild_id, getattr(track, "title", "unknown"))
                            await player.play(track)
                        except Exception:
                            log.exception("Could not retry inactive track guild=%s", guild_id)
                            await self._play_next_queued(guild_id, player)
                    else:
                        if mode == "queue":
                            self.queues[guild_id].append(track)
                        log.warning("Playback inactive for 30s; recovering queue guild=%s title=%r", guild_id, getattr(track, "title", "unknown"))
                        await self._play_next_queued(guild_id, player)
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Track watchdog failed guild=%s", guild_id)
        finally:
            current = self.track_watchdogs.get(guild_id)
            if current is asyncio.current_task():
                self.track_watchdogs.pop(guild_id, None)

    @commands.Cog.listener()
    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
        player = payload.player
        if not player or not player.guild or not payload.track:
            return
        guild_id = player.guild.id
        log.info(
            "Lavalink track started guild=%s title=%r source=%s",
            guild_id,
            getattr(payload.track, "title", "unknown"),
            getattr(payload.track, "source", "unknown"),
        )
        self.cancel_track_watchdog(guild_id)
        self.track_watchdogs[guild_id] = asyncio.create_task(
            self._watch_track(player, payload.track),
            name=f"woodsclub-track-watchdog-{guild_id}",
        )

    async def _play_next_queued(self, guild_id: int, player: wavelink.Player) -> None:
        queue = self.queues[guild_id]
        while queue:
            track = queue.popleft()
            try:
                self.cancel_idle_disconnect(guild_id)
                if not player.connected:
                    raise RuntimeError("Voice player disconnected before track start")
                await player.play(track)
                if player.current is None:
                    raise RuntimeError("Lavalink accepted play request without setting a current track")
                log.info(
                    "Track play request accepted guild=%s title=%r source=%s",
                    guild_id,
                    getattr(track, "title", "unknown"),
                    getattr(track, "source", "unknown"),
                )
                # Install a watchdog immediately as well as from TrackStart. This
                # covers the case where Lavalink accepts a play request but never
                # emits TrackStart, which otherwise leaves the queue stuck forever.
                self.cancel_track_watchdog(guild_id)
                self.track_watchdogs[guild_id] = asyncio.create_task(
                    self._watch_track(player, track),
                    name=f"woodsclub-track-watchdog-{guild_id}",
                )
                return
            except Exception:
                log.exception("Queued track failed to start; trying the next track guild=%s title=%r", guild_id, getattr(track, "title", "unknown"))
        if not self.autoplay_enabled[guild_id] and guild_id not in self.twenty_four_seven:
            self.schedule_idle_disconnect(guild_id, player)

    async def _spotify_track_query(self, url: str) -> str | None:
        """Resolve Spotify track metadata, then match it against playable sources.

        Spotify audio is never streamed. Its public oEmbed metadata is used only
        to identify the track; Lavalink searches YouTube Music/SoundCloud for audio.
        """
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        parts = [part for part in parsed.path.split("/") if part]
        if host not in {"open.spotify.com", "www.spotify.com"} or len(parts) < 2 or parts[0] != "track":
            return None
        canonical_url = f"https://open.spotify.com/track/{parts[1]}"
        timeout = aiohttp.ClientTimeout(total=12)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    "https://open.spotify.com/oembed",
                    params={"url": canonical_url},
                    headers={"User-Agent": "WoodsClubMusic/1.0"},
                ) as response:
                    if response.status != 200:
                        log.warning("Spotify oEmbed returned HTTP %s", response.status)
                        return None
                    metadata = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            log.exception("Could not retrieve Spotify track metadata")
            return None

        title = str(metadata.get("title") or "").strip()
        artist = str(metadata.get("author_name") or "").strip()
        if not title:
            return None
        return f"{title} {artist}".strip()

    async def search_tracks(self, query: str):
        """Search supported sources; Spotify links are metadata-matched, not streamed."""
        query = query.strip()
        spotify_query = None
        if "spotify.com/" in query.lower():
            spotify_query = await self._spotify_track_query(query)
            if spotify_query is None:
                log.warning("Spotify URL is not a supported track link or metadata lookup failed: %s", query[:180])
                return []
            log.info("Spotify track matched by metadata: %r", spotify_query)
            query = spotify_query
        elif query.startswith(("https://", "http://")):
            return await wavelink.Playable.search(query)

        errors = []
        for source in (
            wavelink.TrackSource.YouTubeMusic,
            wavelink.TrackSource.SoundCloud,
            wavelink.TrackSource.YouTube,
        ):
            try:
                results = await wavelink.Playable.search(query, source=source)
                if results:
                    log.info("Music search matched source=%s query=%r", source, query)
                    return results
            except Exception as exc:
                errors.append(f"{source}: {exc}")
                log.warning("Music search source failed; trying fallback source=%s query=%r: %s", source, query, exc)
        if errors:
            raise wavelink.LavalinkLoadException("All configured music search sources failed.")
        return []

    def _schedule_247_reconnect(self, guild_id: int, reason: str) -> None:
        current = self._247_reconnect_tasks.get(guild_id)
        if current and not current.done():
            return
        task = asyncio.create_task(
            self._ensure_247_connection(guild_id, reason),
            name=f"woodsclub-247-reconnect-{guild_id}",
        )
        self._247_reconnect_tasks[guild_id] = task

        def _clear(done: asyncio.Task, *, gid: int = guild_id) -> None:
            if self._247_reconnect_tasks.get(gid) is done:
                self._247_reconnect_tasks.pop(gid, None)
            if not done.cancelled():
                try:
                    done.result()
                except Exception:
                    log.exception("24/7 reconnect task crashed guild=%s", gid)

        task.add_done_callback(_clear)

    async def _clear_stale_247_voice_session(self, guild: discord.Guild, channel_id: int) -> None:
        """Fully release an old Discord voice session before starting a new handshake.

        Stage channels can deliver the old session's voice-state disconnect after a
        reconnect has already started. Starting channel.connect() during that window
        can leave discord.py waiting forever for the new voice-state/server handshake.
        """
        me = guild.me or await guild.fetch_member(self.bot.user.id)
        voice_channel = me.voice.channel if me.voice else None
        voice_client = guild.voice_client

        if voice_client is not None:
            try:
                await voice_client.disconnect(force=True)
            except TypeError:
                await voice_client.disconnect()
            except Exception:
                log.warning(
                    "Could not disconnect stale Discord voice client guild=%s channel=%s",
                    guild.id, channel_id, exc_info=True,
                )
        elif voice_channel is not None:
            # A cached Discord voice state without a usable Wavelink player is
            # still a live gateway session. Explicitly request its release.
            await guild.change_voice_state(channel=None)

        # Do not begin a second Stage voice handshake until Discord has processed
        # the previous session's disconnect event.
        for _ in range(20):
            me = guild.me or await guild.fetch_member(self.bot.user.id)
            voice_channel = me.voice.channel if me.voice else None
            if guild.voice_client is None and voice_channel is None:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError(
                "Discord has not released the previous voice session; refusing to overlap Stage voice handshakes."
            )

        # Let the gateway/voice-server teardown settle before channel.connect().
        await asyncio.sleep(1.0)

    async def _ensure_247_connection(self, guild_id: int, reason: str = "verification") -> bool:
        async with self._voice_connection_locks[guild_id]:
            channel_id = self.twenty_four_seven.get(guild_id)
            if not channel_id:
                return False
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                log.warning("24/7 reconnect skipped: guild is not cached guild=%s", guild_id)
                return False

            for attempt in range(1, 6):
                player = None
                try:
                    channel = guild.get_channel(channel_id)
                    if channel is None:
                        channel = await self.bot.fetch_channel(channel_id)
                    if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
                        log.error("Saved 24/7 channel is unavailable or not a voice channel guild=%s channel=%s", guild_id, channel_id)
                        return False

                    player = self.get_player(guild)
                    me = guild.me or await guild.fetch_member(self.bot.user.id)
                    voice_channel = me.voice.channel if me.voice else None
                    player_ok = bool(player and player.connected and player.channel and player.channel.id == channel_id)
                    voice_ok = bool(voice_channel and voice_channel.id == channel_id)

                    if player_ok and voice_ok:
                        if isinstance(channel, discord.StageChannel) and me.voice and me.voice.suppress:
                            try:
                                await me.edit(suppress=False)
                                log.info("Requested Stage speaker status guild=%s channel=%s", guild_id, channel_id)
                            except discord.Forbidden:
                                log.warning("Connected to Stage Channel as audience; Mute Members / Stage moderator permission is needed to unsuppress guild=%s", guild_id)
                        log.info("Verified 24/7 voice connection guild=%s channel=%s reason=%s", guild_id, channel_id, reason)
                        return True

                    log.warning(
                        "Preparing clean 24/7 voice reconnect guild=%s channel=%s attempt=%s "
                        "player_exists=%s player_connected=%s player_channel=%s discord_channel=%s",
                        guild_id, channel_id, attempt, player is not None,
                        bool(player and player.connected),
                        getattr(getattr(player, "channel", None), "id", None),
                        getattr(voice_channel, "id", None),
                    )
                    await self._clear_stale_247_voice_session(guild, channel_id)

                    log.info(
                        "24/7 voice reconnect attempt %s/5 guild=%s channel=%s reason=%s",
                        attempt, guild_id, channel_id, reason,
                    )
                    player = await channel.connect(
                        cls=wavelink.Player, self_deaf=True, self_mute=False, timeout=60
                    )

                    # Discord's voice-state cache can update shortly after connect().
                    me = guild.me or await guild.fetch_member(self.bot.user.id)
                    for _ in range(20):
                        voice_channel = me.voice.channel if me.voice else None
                        if (
                            self.get_player(guild) is player and player.connected
                            and player.channel and player.channel.id == channel_id
                            and voice_channel and voice_channel.id == channel_id
                        ):
                            break
                        await asyncio.sleep(0.5)
                        me = guild.me or await guild.fetch_member(self.bot.user.id)

                    voice_channel = me.voice.channel if me.voice else None
                    verified = bool(
                        self.get_player(guild) is player and player.connected
                        and player.channel and player.channel.id == channel_id
                        and voice_channel and voice_channel.id == channel_id
                    )
                    if not verified:
                        raise RuntimeError(
                            "Discord did not confirm the new Stage voice session in the expected channel."
                        )

                    if isinstance(channel, discord.StageChannel) and me.voice and me.voice.suppress:
                        try:
                            await me.edit(suppress=False)
                            await asyncio.sleep(1)
                            me = guild.me or await guild.fetch_member(self.bot.user.id)
                            if me.voice and me.voice.suppress:
                                log.warning(
                                    "Connected to Stage Channel as audience; grant Mute Members / Stage moderator permission to become a speaker guild=%s",
                                    guild_id,
                                )
                            else:
                                log.info("Unsuppressed WoodsClub as a Stage speaker guild=%s channel=%s", guild_id, channel_id)
                        except discord.Forbidden:
                            log.warning(
                                "Connected to Stage Channel as audience; grant Mute Members / Stage moderator permission guild=%s",
                                guild_id,
                            )

                    log.info("Verified 24/7 voice connection guild=%s channel=%s", guild_id, channel_id)
                    return True
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception(
                        "24/7 reconnect attempt %s/5 failed guild=%s channel=%s",
                        attempt, guild_id, channel_id,
                    )
                    # If connect() failed part-way through, release its partial
                    # VoiceClient before the next attempt to avoid overlapping sessions.
                    try:
                        await self._clear_stale_247_voice_session(guild, channel_id)
                    except Exception:
                        log.warning(
                            "Could not fully clear failed 24/7 voice attempt guild=%s channel=%s",
                            guild_id, channel_id, exc_info=True,
                        )
                    if attempt < 5:
                        await asyncio.sleep(min(5 * (2 ** (attempt - 1)), 30))

            log.error(
                "24/7 voice connection could not be restored after 5 attempts guild=%s channel=%s; periodic monitor will retry",
                guild_id, channel_id,
            )
            return False

    async def _monitor_247_connections(self) -> None:
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            for guild_id, channel_id in list(self.twenty_four_seven.items()):
                current = self._247_reconnect_tasks.get(guild_id)
                if current and not current.done():
                    continue
                guild = self.bot.get_guild(guild_id)
                player = self.get_player(guild) if guild else None
                me = guild.me if guild else None
                voice_channel = me.voice.channel if me and me.voice else None
                if not (
                    player and player.connected and player.channel
                    and player.channel.id == channel_id
                    and voice_channel and voice_channel.id == channel_id
                ):
                    self._schedule_247_reconnect(guild_id, "periodic voice-state check")
            await asyncio.sleep(30)

    async def _restore_247_connections(self) -> None:
        await self.bot.wait_until_ready()
        fixed_stage_channel_id = 1571004588545544192
        try:
            fixed_channel = self.bot.get_channel(fixed_stage_channel_id)
            if fixed_channel is None:
                fixed_channel = await self.bot.fetch_channel(fixed_stage_channel_id)
            if not isinstance(fixed_channel, discord.StageChannel):
                log.error("Configured always-on music channel %s is not a Stage Channel", fixed_stage_channel_id)
            else:
                guild_id = fixed_channel.guild.id
                previous = self.twenty_four_seven.get(guild_id)
                self.twenty_four_seven[guild_id] = fixed_stage_channel_id
                if not self._save_247_settings():
                    if previous is None:
                        self.twenty_four_seven.pop(guild_id, None)
                    else:
                        self.twenty_four_seven[guild_id] = previous
                    log.error("Could not persist always-on Stage Channel setting guild=%s", guild_id)
                else:
                    log.info("Configured always-on Stage Channel guild=%s channel=%s", guild_id, fixed_stage_channel_id)
        except discord.NotFound:
            log.error("Configured always-on Stage Channel %s was not found", fixed_stage_channel_id)
        except discord.Forbidden:
            log.error("Cannot access configured always-on Stage Channel %s; check View Channel and Connect permissions", fixed_stage_channel_id)
        except Exception:
            log.exception("Could not resolve configured always-on Stage Channel %s", fixed_stage_channel_id)

        for guild_id in list(self.twenty_four_seven):
            self._schedule_247_reconnect(guild_id, "startup/Lavalink node ready")

        if not self._247_monitor_task or self._247_monitor_task.done():
            self._247_monitor_task = asyncio.create_task(
                self._monitor_247_connections(), name="woodsclub-247-voice-monitor"
            )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if not self.bot.user or member.id != self.bot.user.id:
            return
        guild_id = member.guild.id
        expected_channel_id = self.twenty_four_seven.get(guild_id)
        if not expected_channel_id:
            return

        after_channel_id = after.channel.id if after.channel else None
        before_channel_id = before.channel.id if before.channel else None
        if after_channel_id == expected_channel_id:
            if isinstance(after.channel, discord.StageChannel) and after.suppress:
                self._schedule_247_reconnect(guild_id, "Stage speaker state changed to suppressed")
            return

        reconnect_task = self._247_reconnect_tasks.get(guild_id)
        if reconnect_task and not reconnect_task.done():
            log.debug(
                "Voice-state update received during managed 24/7 reconnect guild=%s before=%s after=%s",
                guild_id, before_channel_id, after_channel_id,
            )
            return

        log.warning(
            "Discord voice-state change detected for 24/7 bot connection guild=%s expected_channel=%s before=%s after=%s",
            guild_id, expected_channel_id, before_channel_id, after_channel_id
        )
        self._schedule_247_reconnect(guild_id, "Discord voice-state disconnect/move event")

    @commands.Cog.listener()
    async def on_wavelink_node_disconnected(self, payload: wavelink.NodeDisconnectedEventPayload):
        """Snapshot active players before Wavelink reconnects to a lost Lavalink node."""
        node = payload.node
        for player in list(getattr(node, "players", {}).values()):
            guild = getattr(player, "guild", None)
            if guild is None:
                continue
            guild_id = guild.id
            track = getattr(player, "current", None)
            position = max(0, int(getattr(player, "position", 0) or 0))
            self.cancel_track_watchdog(guild_id)
            if track is not None:
                self._node_recovery[guild_id] = {
                    "player": player,
                    "track": track,
                    "position": position,
                    "paused": bool(getattr(player, "paused", False)),
                }
            log.warning(
                "Lavalink disconnected; saved playback state guild=%s track=%r position_ms=%s queued=%s",
                guild_id, getattr(track, "title", None), position, len(self.queues[guild_id])
            )

    async def _recover_node_players(self, node: wavelink.Node) -> None:
        await asyncio.sleep(2)
        for guild_id, state in list(self._node_recovery.items()):
            player = state["player"]
            track = state["track"]
            if getattr(player, "node", None) != node:
                continue
            if self.get_player(player.guild) is not player or not player.connected:
                log.warning("Cannot restore Lavalink playback because voice player is no longer connected guild=%s", guild_id)
                continue
            async with self.locks[guild_id]:
                if player.current is not None and player.current != track:
                    self._node_recovery.pop(guild_id, None)
                    continue
                position = max(0, int(state["position"]))
                length = getattr(track, "length", None)
                if length and position >= max(0, int(length) - 3000):
                    log.info("Interrupted track was already at its end; advancing queue guild=%s", guild_id)
                    self._node_recovery.pop(guild_id, None)
                    await self._play_next_queued(guild_id, player)
                    continue
                try:
                    log.warning(
                        "Restoring interrupted track after fresh Lavalink session guild=%s title=%r position_ms=%s",
                        guild_id, getattr(track, "title", "unknown"), position
                    )
                    await player.play(track, start=position)
                    if state["paused"]:
                        await player.pause(True)
                    self._node_recovery.pop(guild_id, None)
                except Exception:
                    log.exception("Could not restore interrupted track guild=%s; trying queued tracks", guild_id)
                    self._node_recovery.pop(guild_id, None)
                    await self._play_next_queued(guild_id, player)

    @commands.Cog.listener()
    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
        log.info("Lavalink node ready: %s | resumed=%s", payload.node.identifier, payload.resumed)
        if not payload.resumed and self._node_recovery:
            asyncio.create_task(
                self._recover_node_players(payload.node),
                name="woodsclub-lavalink-playback-recovery",
            )
        if not self._restore_task or self._restore_task.done():
            self._restore_task = asyncio.create_task(
                self._restore_247_connections(), name="woodsclub-restore-247"
            )
        if not self._247_monitor_task or self._247_monitor_task.done():
            self._247_monitor_task = asyncio.create_task(
                self._monitor_247_connections(), name="woodsclub-247-voice-monitor"
            )

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
        reason = str(payload.reason).lower().rsplit(".", 1)[-1].replace("_", "")
        # Lavalink emits REPLACED when player.play(next_track) supersedes the
        # previous track. Advancing on that event consumes/skips queue entries.
        if reason == "replaced":
            log.debug("Ignoring replaced-track end event guild=%s title=%r", getattr(getattr(payload, "player", None), "guild", None) and payload.player.guild.id, getattr(getattr(payload, "track", None), "title", "unknown"))
            return
        if reason not in {"finished", "stopped", "loadfailed"}:
            log.debug("Ignoring non-advancing track end reason=%s", reason)
            return
        player = payload.player
        if not player or not player.guild:
            return
        guild_id = player.guild.id
        log.info(
            "Lavalink track ended guild=%s reason=%s title=%r",
            guild_id,
            reason,
            getattr(payload.track, "title", "unknown"),
        )
        self.cancel_track_watchdog(guild_id)
        async with self.locks[guild_id]:
            # A late end event for the previous track must not advance a queue
            # after an exception handler or recovery path has started a newer one.
            if payload.track and player.current and player.current != payload.track:
                log.debug("Ignoring stale track-end event guild=%s title=%r", guild_id, getattr(payload.track, "title", "unknown"))
                return
            mode = self.loop_modes[guild_id]
            if reason == "finished" and mode == "track" and payload.track:
                try:
                    await player.play(payload.track)
                except Exception:
                    log.exception("Could not repeat current track guild=%s", guild_id)
                    await self._play_next_queued(guild_id, player)
                return
            if reason == "finished" and mode == "queue" and payload.track:
                self.queues[guild_id].append(payload.track)
            if reason == "finished" and mode == "playlist" and not self.queues[guild_id]:
                self.queues[guild_id].extend(self.active_playlist_tracks.get(guild_id, []))
            # Do not gate on player.playing here: Wavelink documents that its
            # cached value can remain true immediately after skip/stop.
            await self._play_next_queued(guild_id, player)

    @commands.Cog.listener()
    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload):
        player = getattr(payload, "player", None)
        track = getattr(payload, "track", None)
        if not player or not player.guild:
            return
        guild_id = player.guild.id
        log.warning(
            "Lavalink track exception guild=%s title=%r error=%s",
            guild_id,
            getattr(track, "title", "unknown"),
            getattr(getattr(payload, "exception", None), "message", "unknown"),
        )
        # Some Lavalink failures do not produce a useful TrackEnd event.
        # Advance only if this failed track is still current; if a newer track
        # has already started, its queue must not be touched.
        self.cancel_track_watchdog(guild_id)
        async with self.locks[guild_id]:
            if track is not None and player.current != track:
                return
            await self._play_next_queued(guild_id, player)

    @commands.Cog.listener()
    async def on_wavelink_track_stuck(self, payload: wavelink.TrackStuckEventPayload):
        player = payload.player
        if not player or not player.guild:
            return
        guild_id = player.guild.id
        track = getattr(payload, "track", None)
        log.warning("Lavalink track stuck guild=%s title=%r", guild_id, getattr(track, "title", "unknown"))
        try:
            await player.skip()
        except Exception:
            log.exception("Could not skip stuck track guild=%s", guild_id)
            # If Lavalink cannot process skip, recover the queue directly,
            # guarded against accidentally replacing a newer current track.
            async with self.locks[guild_id]:
                if track is not None and player.current != track:
                    return
                await self._play_next_queued(guild_id, player)

    @app_commands.command(name="play", description="Play a song or add it to the server music queue")
    @app_commands.describe(query="Song name, YouTube/SoundCloud URL, or playlist URL")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, query: str):
        query = query.strip()
        if not query or len(query) > 500:
            return await interaction.response.send_message("Enter a song name or URL (maximum 500 characters).", ephemeral=True)
        await interaction.response.defer(thinking=True)
        try:
            player = await self._connect_member_channel(interaction)
            try:
                results = await self.search_tracks(query)
            except wavelink.LavalinkLoadException:
                return await interaction.followup.send(
                    "I couldn't load that song from SoundCloud, YouTube Music, or YouTube. Try a different song name.",
                    ephemeral=True,
                )
            if not results:
                return await interaction.followup.send(
                    "I couldn't find that song on SoundCloud, YouTube Music, or YouTube. Check the spelling and try again.",
                    ephemeral=True,
                )
            # /play is deliberately single-track: even if the backend resolves
            # a playlist URL, only its first playable track is used.
            if isinstance(results, wavelink.Playlist):
                tracks = list(results.tracks[:1])
            else:
                tracks = list(results[:1])
            if not tracks:
                return await interaction.followup.send("I couldn't find a playable song.", ephemeral=True)
            async with self.locks[interaction.guild.id]:
                self.cancel_idle_disconnect(interaction.guild.id)
                queue = self.queues[interaction.guild.id]
                available = max(0, self.MAX_QUEUE_SIZE - len(queue))
                if available == 0:
                    return await interaction.followup.send("The queue is full (100 upcoming tracks). Wait for some songs to finish before adding more.", ephemeral=True)
                tracks = tracks[:available]
                queue.extend(tracks)
                # Wavelink can retain a stale `current` track after a failed or ended
                # playback. If it is not playing or paused, treat the player as idle and
                # drain the queue instead of leaving newly requested songs stranded.
                should_start = not player.playing and not player.paused
                if should_start:
                    await self._play_next_queued(interaction.guild.id, player)
            current_track = player.current
            if should_start and not current_track:
                return await interaction.followup.send(
                    "I found that track, but Lavalink couldn't start it. Try another version or source.",
                    ephemeral=True,
                )
            if should_start and current_track:
                message = f"Now playing {current_track.title[:180]}."
            else:
                message = f"Added {tracks[0].title[:180]} to the queue."
            embed = discord.Embed(description=f"🎶 {message}", color=0xD6B36A)
            display_track = current_track if should_start and current_track else tracks[0]
            embed.add_field(name="Duration", value=_duration(display_track.length), inline=True)
            embed.add_field(name="Requested by", value=interaction.user.mention, inline=True)
            embed.set_footer(text="WoodsClub Music • Made by Himanshu")
            await interaction.followup.send(
                embed=embed,
                view=MusicControls(self, interaction.guild.id, track=display_track, requester_id=interaction.user.id),
            )
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Music playback failed guild=%s", interaction.guild.id)
            await interaction.followup.send("I couldn't connect to voice or Lavalink. Check bot permissions and Lavalink connection.", ephemeral=True)
        except Exception:
            log.exception("Unexpected /play failure guild=%s", interaction.guild.id)
            await interaction.followup.send("Music could not be started. Please try again.", ephemeral=True)

    playlist = app_commands.Group(name="playlist", description="Create, view, and play personal or external playlists")

    @playlist.command(name="create", description="Create a personal Premium playlist (maximum 2)")
    @app_commands.describe(name="Name for your new playlist")
    @app_commands.guild_only()
    async def playlist_create(self, interaction: discord.Interaction, name: str):
        name = name.strip()
        if not _user_has_premium(interaction.user.id):
            return await interaction.response.send_message("Creating personal playlists requires WoodsClub Premium.", ephemeral=True)
        if not name or len(name) > 80:
            return await interaction.response.send_message("Playlist names must contain 1–80 characters.", ephemeral=True)
        with SessionLocal() as db:
            rows = db.query(MusicPlaylist).filter_by(user_id=interaction.user.id).all()
            if len(rows) >= 2:
                return await interaction.response.send_message("You can create a maximum of **2 personal playlists**.", ephemeral=True)
            if any(row.name.casefold() == name.casefold() for row in rows):
                return await interaction.response.send_message("You already have a playlist with that name.", ephemeral=True)
            playlist = MusicPlaylist(user_id=interaction.user.id, name=name)
            db.add(playlist)
            db.commit()
        await interaction.response.send_message(f"✅ Created your playlist **{name}**. Use the **Add to my Playlist** button on a /play result to save songs.", ephemeral=True)

    @playlist.command(name="playlist", description="View your personal playlists and saved songs")
    @app_commands.guild_only()
    async def playlist_list(self, interaction: discord.Interaction):
        if not _user_has_premium(interaction.user.id):
            return await interaction.response.send_message("Viewing and playing personal playlists requires WoodsClub Premium.", ephemeral=True)
        with SessionLocal() as db:
            rows = db.query(MusicPlaylist).filter_by(user_id=interaction.user.id).order_by(MusicPlaylist.created_at, MusicPlaylist.id).all()
            data = [(row.name, db.query(MusicPlaylistTrack).filter_by(playlist_id=row.id).count()) for row in rows]
        if not data:
            return await interaction.response.send_message("You don't have any Playlist. Create one with **/playlist create**.", ephemeral=True)
        embed = discord.Embed(title="🎵 Your WoodsClub Playlists", color=0xD6B36A)
        for name, count in data:
            embed.add_field(name=name, value=f"{count} song(s)", inline=False)
        embed.set_footer(text="Personal playlists are global and follow your Discord account.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @playlist.command(name="play", description="Play a saved playlist by name or an external playlist URL")
    @app_commands.describe(query="Your saved playlist name, or a YouTube/SoundCloud playlist URL")
    @app_commands.guild_only()
    async def playlist_play(self, interaction: discord.Interaction, query: str):
        query = query.strip()
        if not query or len(query) > 500:
            return await interaction.response.send_message("Enter a saved playlist name or playlist URL (maximum 500 characters).", ephemeral=True)
        is_url = query.startswith(("https://", "http://"))
        saved_tracks = None
        saved_name = None
        if not is_url:
            if not _user_has_premium(interaction.user.id):
                return await interaction.response.send_message("Playing personal playlists requires WoodsClub Premium. External playlist URLs remain available to everyone.", ephemeral=True)
            with SessionLocal() as db:
                saved = db.query(MusicPlaylist).filter(MusicPlaylist.user_id == interaction.user.id).all()
                chosen = next((row for row in saved if row.name.casefold() == query.casefold()), None)
                if chosen:
                    saved_name = chosen.name
                    saved_tracks = db.query(MusicPlaylistTrack).filter_by(playlist_id=chosen.id).order_by(MusicPlaylistTrack.position, MusicPlaylistTrack.id).all()
                    saved_tracks = [(row.title, row.uri, row.author, row.length) for row in saved_tracks]
            if saved_tracks is None:
                return await interaction.response.send_message("I couldn't find one of your saved playlists with that name. Use **/playlist playlist** to view your playlists.", ephemeral=True)
            if not saved_tracks:
                return await interaction.response.send_message("That playlist is empty. Add songs using the **Add to my Playlist** button on /play results.", ephemeral=True)
        await interaction.response.defer(thinking=True)
        try:
            player = await self._connect_member_channel(interaction)
            tracks = []
            if saved_tracks is not None:
                for title, uri, author, length in saved_tracks[:100]:
                    try:
                        result = await self.search_tracks(uri)
                        if isinstance(result, wavelink.Playlist):
                            playable = list(result.tracks[:1])
                        else:
                            playable = list(result[:1])
                        if playable:
                            tracks.append(playable[0])
                        else:
                            log.warning("Saved playlist track no longer resolves user=%s title=%r uri=%s", interaction.user.id, title, uri[:180])
                    except Exception:
                        log.exception("Could not resolve saved playlist track user=%s title=%r", interaction.user.id, title)
                playlist_name = saved_name or "Saved Playlist"
                if not tracks:
                    return await interaction.followup.send("None of the saved songs could be loaded. The source links may have expired or been removed.", ephemeral=True)
            else:
                try:
                    results = await self.search_tracks(query)
                except wavelink.LavalinkLoadException:
                    return await interaction.followup.send("I couldn't load that playlist. Check the link and try again.", ephemeral=True)
                if not isinstance(results, wavelink.Playlist):
                    return await interaction.followup.send("That link did not resolve to a playlist. Use /play for a single song.", ephemeral=True)
                tracks = list(results.tracks[:100])
                playlist_name = results.name or "External Playlist"
                if not tracks:
                    return await interaction.followup.send("That playlist contains no playable tracks.", ephemeral=True)
            async with self.locks[interaction.guild.id]:
                self.cancel_idle_disconnect(interaction.guild.id)
                queue = self.queues[interaction.guild.id]
                available = max(0, self.MAX_QUEUE_SIZE - len(queue))
                if available == 0:
                    return await interaction.followup.send("The queue is full (100 upcoming tracks). Wait for some songs to finish.", ephemeral=True)
                tracks = tracks[:available]
                queue.extend(tracks)
                self.active_playlist_tracks[interaction.guild.id] = list(tracks)
                self.loop_modes[interaction.guild.id] = "off"
                should_start = not player.playing and not player.paused
                if should_start:
                    await self._play_next_queued(interaction.guild.id, player)
            current_track = player.current
            if should_start and not current_track:
                return await interaction.followup.send("I found the playlist, but Lavalink couldn't start it. Try again.", ephemeral=True)
            embed = discord.Embed(description=f"🎶 Added **{len(tracks)}** tracks from **{playlist_name[:150]}** to the queue.", color=0xD6B36A)
            embed.add_field(name="Requested by", value=interaction.user.mention, inline=True)
            embed.set_footer(text="WoodsClub Music • Made by Himanshu")
            await interaction.followup.send(embed=embed, view=MusicControls(self, interaction.guild.id))
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Playlist playback failed guild=%s", interaction.guild.id)
            await interaction.followup.send("I couldn't connect to voice or Lavalink. Check bot permissions and Lavalink connection.", ephemeral=True)
        except Exception:
            log.exception("Unexpected /playlist play failure guild=%s", interaction.guild.id)
            await interaction.followup.send("The playlist could not be started. Please try again.", ephemeral=True)

    @app_commands.command(name="pause", description="Pause the current song")
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            await player.pause(True)
            await interaction.response.send_message("⏸️ Music paused.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="resume", description="Resume the current song")
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            await player.pause(False)
            await interaction.response.send_message("▶️ Music resumed.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="skip", description="Skip the current song")
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            if not player.current:
                return await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            await player.skip()
            await interaction.response.send_message("⏭️ Skipped the current track. The next queued song will start automatically.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="stop", description="Stop music and clear the queue")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            self.queues[interaction.guild.id].clear()
            self.cancel_idle_disconnect(interaction.guild.id)
            self.loop_modes[interaction.guild.id] = "off"
            self.active_playlist_tracks.pop(interaction.guild.id, None)
            self.autoplay_enabled[interaction.guild.id] = False
            player.autoplay = wavelink.AutoPlayMode.disabled
            await player.stop()
            if interaction.guild.id not in self.twenty_four_seven:
                await player.disconnect()
            await interaction.response.send_message(
                "⏹️ Music stopped and the queue was cleared."
                + (" 24/7 mode is keeping me connected." if interaction.guild.id in self.twenty_four_seven else " I left the voice channel.")
            )
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    queue = app_commands.Group(name="queue", description="View or manage the music queue")

    @queue.command(name="show", description="Show the current song and upcoming tracks")
    @app_commands.guild_only()
    async def queue_show(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
        player = self.get_player(interaction.guild)
        current = player.current if player else None
        upcoming = list(self.queues[interaction.guild.id])[:10]
        if not current and not upcoming:
            return await interaction.response.send_message("The music queue is empty.", ephemeral=True)
        lines = []
        if current:
            lines.append(f"Now: [{current.title[:100]}]({current.uri}) — {_duration(current.length)}")
        for index, track in enumerate(upcoming, 1):
            lines.append(f"{index}. [{track.title[:100]}]({track.uri}) — {_duration(track.length)}")
        embed = discord.Embed(title="🌲 WoodsClub Music Queue", description="\\n".join(lines)[:4000], color=0xD6B36A)
        embed.set_footer(text=f"{len(self.queues[interaction.guild.id])} track(s) queued")
        await interaction.response.send_message(embed=embed)

    @queue.command(name="clear", description="Clear all upcoming songs from the music queue")
    @app_commands.guild_only()
    async def queue_clear(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Use this command inside a server.", ephemeral=True)
        guild_id = interaction.guild.id
        async with self.locks[guild_id]:
            removed = len(self.queues[guild_id])
            self.queues[guild_id].clear()
            if self.loop_modes[guild_id] in {"queue", "playlist"}:
                self.loop_modes[guild_id] = "off"
                self.active_playlist_tracks.pop(guild_id, None)
        if removed == 0:
            return await interaction.response.send_message("The upcoming queue is already empty.", ephemeral=True)
        await interaction.response.send_message(
            f"🧹 Cleared {removed} queued song(s). The currently playing song will continue."
        )

    @app_commands.command(name="volume", description="Set music volume (1–150%)")
    @app_commands.describe(level="Volume percentage")
    @app_commands.guild_only()
    async def volume(self, interaction: discord.Interaction, level: app_commands.Range[int, 1, 150]):
        try:
            player = await self._require_player(interaction)
            await player.set_volume(level)
            await interaction.response.send_message(f"🔊 Volume set to {level}%.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="loop", description="Set the music loop mode")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Off", value="off"),
        app_commands.Choice(name="Current track", value="track"),
        app_commands.Choice(name="Queue", value="queue"),
        app_commands.Choice(name="Playlist", value="playlist"),
    ])
    @app_commands.guild_only()
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        try:
            await self._require_player(interaction)
            if mode.value == "playlist" and not self.active_playlist_tracks.get(interaction.guild.id):
                return await interaction.response.send_message("Play a playlist first, then enable Playlist loop.", ephemeral=True)
            self.loop_modes[interaction.guild.id] = mode.value
            await interaction.response.send_message(f"🔁 Loop mode set to {mode.name}.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="shuffle", description="Shuffle the upcoming music queue")
    @app_commands.guild_only()
    async def shuffle(self, interaction: discord.Interaction):
        try:
            await self._require_player(interaction)
            queue = list(self.queues[interaction.guild.id])
            if len(queue) < 2:
                return await interaction.response.send_message("Add at least two upcoming tracks before shuffling.", ephemeral=True)
            random.shuffle(queue)
            self.queues[interaction.guild.id] = deque(queue)
            await interaction.response.send_message(f"🔀 Shuffled {len(queue)} upcoming tracks.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="nowplaying", description="Show the currently playing song")
    @app_commands.guild_only()
    async def nowplaying(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild) if interaction.guild else None
        track = player.current if player else None
        if not track:
            return await interaction.response.send_message("Nothing is playing right now.", ephemeral=True)
        embed = discord.Embed(title="🎶 Now Playing", description=f"[{track.title[:200]}]({track.uri})", color=0xD6B36A)
        embed.add_field(name="Artist / uploader", value=str(track.author or "Unknown")[:200], inline=True)
        embed.add_field(name="Duration", value=_duration(track.length), inline=True)
        embed.add_field(name="Volume", value=f"{player.volume}%", inline=True)
        embed.set_footer(text="WoodsClub Music • Made by Himanshu")
        await interaction.response.send_message(embed=embed, view=MusicControls(self, interaction.guild.id))

    @app_commands.command(name="247", description="Keep WoodsClub connected to your voice channel 24/7")
    @app_commands.guild_only()
    async def twenty_four_seven(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            guild_id = interaction.guild.id
            if guild_id in self.twenty_four_seven:
                previous_channel_id = self.twenty_four_seven.pop(guild_id)
                if not self._save_247_settings():
                    self.twenty_four_seven[guild_id] = previous_channel_id
                    return await interaction.response.send_message("I couldn't save that setting, so 24/7 mode remains enabled.", ephemeral=True)
                if not player.playing and not player.paused and not self.queues[guild_id] and not self.autoplay_enabled[guild_id]:
                    self.schedule_idle_disconnect(guild_id, player)
                await interaction.response.send_message("🌙 24/7 mode disabled. I'll leave after 30 seconds if the queue stays empty.")
            else:
                self.cancel_idle_disconnect(guild_id)
                self.twenty_four_seven[guild_id] = player.channel.id
                if not self._save_247_settings():
                    self.twenty_four_seven.pop(guild_id, None)
                    return await interaction.response.send_message("I couldn't save the 24/7 setting. Please check bot storage permissions and try again.", ephemeral=True)
                await interaction.response.send_message(f"♾️ 24/7 mode enabled. I'll stay connected to **{player.channel.name}**, even when the queue is empty.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="autoplay", description="Toggle automatic recommendations when the queue ends")
    @app_commands.guild_only()
    async def autoplay(self, interaction: discord.Interaction):
        try:
            player = await self._require_player(interaction)
            enabled = not self.autoplay_enabled[interaction.guild.id]
            self.autoplay_enabled[interaction.guild.id] = enabled
            player.autoplay = wavelink.AutoPlayMode.enabled if enabled else wavelink.AutoPlayMode.disabled
            await interaction.response.send_message(f"✨ Autoplay {'enabled' if enabled else 'disabled'}.")
        except RuntimeError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)


async def _connect_lavalink(bot: commands.Bot, uri: str, password: str):
    node = wavelink.Node(uri=uri, password=password, identifier="WoodsClub-Lavalink")
    for attempt in range(1, 6):
        try:
            await wavelink.Pool.connect(nodes=[node], client=bot)
            log.info("Connected to WoodsClub Lavalink node at %s", uri)
            return
        except Exception:
            log.exception("Lavalink connection attempt %s/5 failed", attempt)
            if attempt < 5:
                await asyncio.sleep(min(15 * attempt, 60))
    log.error("Lavalink is unavailable. Music commands remain registered; configure the node and restart the bot.")


async def setup_music(bot: commands.Bot):
    await bot.add_cog(MusicCog(bot))
    uri = os.getenv("WAVELINK_URI", "").strip()
    password = os.getenv("WAVELINK_PASSWORD", os.getenv("LAVALINK_SERVER_PASSWORD", "")).strip()
    if not uri or not password:
        log.warning("Music commands registered, but WAVELINK_URI and WAVELINK_PASSWORD are not configured.")
        return
    asyncio.create_task(_connect_lavalink(bot, uri, password), name="woodsclub-lavalink-connect")
