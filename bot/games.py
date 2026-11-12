"""Persistent multiplayer games for WoodsClub."""
from __future__ import annotations
import asyncio, random, logging
from datetime import datetime, timezone
import discord, chess
from discord import app_commands
from discord.ext import commands
from database.core import SessionLocal
from database.models import EconomyAccount, GameSession, GameStat, GameReward

COINS={"dungeon":120,"spy":45,"escape":90,"treasure":70,"chess":35,"connect4":35}
log = logging.getLogger('woodsclub.games')

XP={"dungeon":35,"spy":15,"escape":25,"treasure":20,"chess":12,"connect4":12}
MAX={"dungeon":5,"spy":12,"escape":8,"treasure":20,"chess":2,"connect4":2}
MIN={"dungeon":2,"spy":4,"escape":2,"treasure":2,"chess":2,"connect4":2}
RIDDLES=[("I speak without a mouth and hear without ears. What am I?","echo"),("What has keys but cannot open locks?","piano"),("The more you take, the more you leave behind. What are they?","footsteps"),("What has a neck but no head?","bottle"),("What gets wetter as it dries?","towel")]
TREASURES=["Ancient Crown","Emerald Cache","Golden Relic","Dragon Egg","Royal Chest"]

def _board4(board):
    return "\n".join("".join({0:"⚫",1:"🔴",2:"🟡"}[x] for x in row) for row in board)+"\n① ② ③ ④ ⑤ ⑥ ⑦"
def _won4(b,t):
    for r in range(6):
        for c in range(7):
            if b[r][c]!=t: continue
            for dr,dc in ((0,1),(1,0),(1,1),(1,-1)):
                if all(0<=r+i*dr<6 and 0<=c+i*dc<7 and b[r+i*dr][c+i*dc]==t for i in range(4)): return True
    return False
def _finish(db,row,winners,reason="win"):
    if row.status=="finished": return
    winners=set(map(int,winners))
    for uid in row.players:
        stat=db.get(GameStat,(row.guild_id,int(uid),row.game_type))
        if stat is None:
            stat=GameStat(guild_id=row.guild_id,user_id=int(uid),game_type=row.game_type,played=0,wins=0,losses=0,draws=0,xp=0)
            db.add(stat)
        stat.played+=1
        if int(uid) in winners:
            stat.wins+=1;stat.xp+=XP[row.game_type]
            day_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            paid_today = db.query(GameReward).filter(GameReward.user_id == int(uid), GameReward.created_at >= day_start).count()
            if paid_today < 3 and db.query(GameReward).filter_by(session_id=row.id,user_id=int(uid),reason=reason).first() is None:
                acc=db.get(EconomyAccount,int(uid))
                if acc is None: acc=EconomyAccount(user_id=int(uid),balance=0,bank=0);db.add(acc);db.flush()
                acc.balance+=COINS[row.game_type]
                db.add(GameReward(session_id=row.id,user_id=int(uid),amount=COINS[row.game_type],reason=reason))
        else: stat.losses+=1
    row.status="finished"
def _embed(row):
    s=row.state or {}; names=" ".join(f"<@{u}>" for u in row.players)
    labels={"dungeon":"Dungeon Raid","spy":"Who's the Spy?","escape":"Escape Room","treasure":"Treasure Hunt","chess":"Chess","connect4":"Connect Four"}
    e=discord.Embed(title=f"WoodsClub Games • {labels[row.game_type]} #{row.id}",color=0xD6AD55)
    e.add_field(name=f"Players ({len(row.players)}/{MAX[row.game_type]})",value=names or "No players",inline=False)
    e.add_field(name="Status",value=row.status.title())
    if row.status=="lobby": e.description=f"<@{row.host_id}> created this lobby. Join, then the host starts it."
    elif row.game_type=="dungeon": e.description=f"Forest Guardian HP: {s.get('boss_hp',100)}. Use `/dungeon attack`."
    elif row.game_type=="spy": e.description="Share clues, discuss, then vote using `/spy clue` and `/spy vote`. Roles are sent by DM."
    elif row.game_type=="escape": e.description=f"Room {s.get('room',1)}/3: {s.get('riddle')}. Submit with `/escape solve`."
    elif row.game_type=="treasure": e.description=f"Expedition {s.get('round',0)}/5 • Treasures found: {s.get('finds',0)}. Use `/treasure explore`."
    elif row.game_type=="chess":
        board=chess.Board(s.get("fen",chess.STARTING_FEN))
        e.description=f"White: <@{s.get('white')}> • Black: <@{s.get('black')}>\n```\n{board.unicode(borders=True, empty_square='·')}\n```\n"+("Choose a piece, choose its destination, then press **Confirm move**." if row.status=="active" else "Start the match to play.")
    elif row.game_type=="connect4": e.description=f"🔴 <@{s.get('red')}> • 🟡 <@{s.get('yellow')}>\n{_board4(s.get('board',[[0]*7 for _ in range(6)]))}\nUse the column buttons below to drop a piece."
    return e

class LobbyView(discord.ui.View):
    def __init__(self,cog,gid): super().__init__(timeout=300);self.cog=cog;self.gid=gid
    @discord.ui.button(label="Join Game",emoji="🎮",style=discord.ButtonStyle.success)
    async def join(self,i: discord.Interaction,b: discord.ui.Button):
        await i.response.defer(ephemeral=True,thinking=True)
        msg=await self.cog._join(self.gid,i.user.id,i.guild_id)
        await i.followup.send(msg,ephemeral=True);await self.cog.refresh(i.message,self.gid)
    @discord.ui.button(label="Start Game",emoji="▶️",style=discord.ButtonStyle.primary)
    async def start(self,i: discord.Interaction,b: discord.ui.Button):
        await i.response.defer(ephemeral=True,thinking=True)
        msg=await self.cog._start(self.gid,i.user.id,i.guild_id)
        await i.followup.send(msg,ephemeral=True);await self.cog.refresh(i.message,self.gid)

class ConnectFourView(discord.ui.View):
    def __init__(self,cog,gid):
        super().__init__(timeout=600);self.cog=cog;self.gid=gid
        for col in range(7):
            b=discord.ui.Button(label=str(col+1),row=0,custom_id=f"wcgame:c4:{gid}:{col}")
            b.callback=self.drop;self.add_item(b)
    async def drop(self,i: discord.Interaction):
        col=i.data["custom_id"].rsplit(":",1)[1]
        await i.response.defer(ephemeral=True,thinking=True)
        msg=await self.cog._move(self.gid,i.guild_id,i.user.id,col)
        await i.followup.send(msg,ephemeral=True);await self.cog.refresh(i.message,self.gid)

class ChessBoardView(discord.ui.View):
    """Interactive chess UI: select a piece, destination, then confirm."""
    def __init__(self,cog,gid,row):
        super().__init__(timeout=900)
        self.cog=cog;self.gid=gid;self.row=row
        self.selected_from=None;self.selected_uci=None;self.page=0
        self._build()

    def _build(self):
        self.clear_items()
        state=self.row.state or {}
        board=chess.Board(state.get("fen",chess.STARTING_FEN))
        current_uid=state.get("white") if board.turn else state.get("black")
        if self.selected_from is None:
            squares=sorted({m.from_square for m in board.legal_moves})
            options=[discord.SelectOption(label=f"{chess.square_name(sq)} · {board.piece_at(sq).symbol()}",value=chess.square_name(sq)) for sq in squares]
            select=discord.ui.Select(placeholder="1/2 · Select your piece",min_values=1,max_values=1,options=options[:25])
            async def choose_piece(i):
                if i.user.id!=current_uid:
                    return await i.response.send_message("It is not your turn.",ephemeral=True)
                self.selected_from=chess.parse_square(select.values[0]);self.page=0;self._build()
                await i.response.edit_message(embed=_embed(self.row),view=self)
            select.callback=choose_piece;self.add_item(select)
        else:
            moves=[m for m in board.legal_moves if m.from_square==self.selected_from]
            options=[]
            for m in moves:
                label=f"{chess.square_name(m.to_square)}"
                if m.promotion: label+=f" = {chess.piece_name(m.promotion).title()}"
                options.append(discord.SelectOption(label=label,value=m.uci()))
            pages=[options[n:n+25] for n in range(0,len(options),25)] or [[]]
            self.page=min(self.page,len(pages)-1)
            select=discord.ui.Select(placeholder="2/2 · Select destination",min_values=1,max_values=1,options=pages[self.page])
            async def choose_destination(i):
                if i.user.id!=current_uid:
                    return await i.response.send_message("It is not your turn.",ephemeral=True)
                self.selected_uci=select.values[0];self._build()
                await i.response.edit_message(embed=_embed(self.row),view=self)
            select.callback=choose_destination;self.add_item(select)
            if len(pages)>1:
                prev=discord.ui.Button(label="Previous",style=discord.ButtonStyle.secondary,disabled=self.page==0,row=1)
                nxt=discord.ui.Button(label="Next",style=discord.ButtonStyle.secondary,disabled=self.page>=len(pages)-1,row=1)
                async def go_prev(i):
                    self.page=max(0,self.page-1);self._build()
                    await i.response.edit_message(embed=_embed(self.row),view=self)
                async def go_next(i):
                    self.page=min(len(pages)-1,self.page+1);self._build()
                    await i.response.edit_message(embed=_embed(self.row),view=self)
                prev.callback=go_prev;nxt.callback=go_next;self.add_item(prev);self.add_item(nxt)
            confirm=discord.ui.Button(label="Confirm move",emoji="♟️",style=discord.ButtonStyle.success,disabled=not self.selected_uci,row=2)
            cancel=discord.ui.Button(label="Cancel selection",style=discord.ButtonStyle.secondary,row=2)
            async def do_confirm(i):
                if i.user.id!=current_uid:
                    return await i.response.send_message("It is not your turn.",ephemeral=True)
                await i.response.defer()
                result=await self.cog.move_logic(self.gid,i.guild_id,i.user.id,self.selected_uci)
                if result.startswith(("Active match/player not found","It is not your turn","Illegal move")):
                    return await i.followup.send(result,ephemeral=True)
                fresh=await self.cog.db(self.cog.getrow,self.gid)
                if fresh:
                    self.row=fresh;self.selected_from=None;self.selected_uci=None;self.page=0
                    self._build()
                    await i.edit_original_response(content=result,embed=_embed(fresh),view=self if fresh.status=="active" else None)
                else:
                    await i.edit_original_response(content=result,embed=None,view=None)
            async def do_cancel(i):
                self.selected_from=None;self.selected_uci=None;self.page=0;self._build()
                await i.response.edit_message(embed=_embed(self.row),view=self)
            confirm.callback=do_confirm;cancel.callback=do_cancel
            self.add_item(confirm);self.add_item(cancel)

    async def interaction_check(self,i):
        if not i.guild or i.guild.id!=self.row.guild_id:
            await i.response.send_message("This chessboard belongs to another server.",ephemeral=True);return False
        return True


class GamesCog(commands.Cog):
    def __init__(self,bot):
        self.bot=bot
        groups = {
            "chess": ("Play chess against another member", self.create_chess, [("start","Start the match",self.start),("board","Open the interactive chessboard",self.board),("leaderboard","View chess rankings",self.leaderboard_chess)]),
            "connect4": ("Play Connect Four against another member", self.create_connect4, [("start","Start the match",self.start),("move","Drop a piece in column 1-7",self.move),("board","Show the Connect Four board",self.board),("leaderboard","View Connect Four rankings",self.leaderboard_connect4)]),
            "dungeon": ("Play a multiplayer Dungeon Raid", self.create_dungeon, [("join","Join a raid lobby",self.join),("start","Start the raid",self.start),("attack","Attack the Dungeon boss",self.attack),("leaderboard","View Dungeon Raid rankings",self.leaderboard_dungeon)]),
            "spy": ("Play Who's the Spy?", self.create_spy, [("join","Join a Spy lobby",self.join),("start","Start the game",self.start),("role","Privately check your role",self.role),("clue","Submit your clue",self.clue),("vote","Vote for the Spy",self.vote),("leaderboard","View Spy rankings",self.leaderboard_spy)]),
            "escape": ("Play the Escape Room", self.create_escape, [("join","Join an Escape Room lobby",self.join),("start","Start the Escape Room",self.start),("solve","Submit a puzzle answer",self.solve),("hint","Get a puzzle hint",self.hint),("leaderboard","View Escape Room rankings",self.leaderboard_escape)]),
            "treasure": ("Play a multiplayer Treasure Hunt", self.create_treasure, [("join","Join a Treasure Hunt lobby",self.join),("start","Start the expedition",self.start),("explore","Explore for treasure",self.explore),("leaderboard","View Treasure Hunt rankings",self.leaderboard_treasure)]),
        }
        for name, (description, create_callback, commands) in groups.items():
            group = app_commands.Group(name=name, description=description)
            group.add_command(app_commands.Command(name="create", description="Create a game lobby", callback=create_callback))
            for command_name, command_description, callback in commands:
                group.add_command(app_commands.Command(name=command_name, description=command_description, callback=callback))
            bot.tree.add_command(group)
    async def db(self,fn,*args): return await asyncio.to_thread(fn,*args)
    def create_db(self,guild,channel,host,kind,opponent):
        with SessionLocal() as db:
            players=[host];s={}
            if kind in ("chess","connect4"):
                if not opponent or opponent==host:return {"error":"Select a different opponent."}
                players.append(opponent)
                s={"white":host,"black":opponent,"fen":chess.STARTING_FEN} if kind=="chess" else {"red":host,"yellow":opponent,"board":[[0]*7 for _ in range(6)],"turn":1}
            elif kind=="dungeon":s={"boss_hp":100,"hp":{str(host):100}}
            elif kind=="spy":s={"clues":{},"votes":{}}
            elif kind=="escape":
                q,a=random.choice(RIDDLES);s={"room":1,"riddle":q,"answer":a,"hints":0}
            else:s={"round":0,"finds":0,"treasure":random.choice(TREASURES)}
            row=GameSession(guild_id=guild,channel_id=channel,game_type=kind,host_id=host,players=players,state=s,status="lobby")
            db.add(row);db.commit();return {"id":row.id}
    async def create_for(self,i: discord.Interaction,kind:str,opponent:discord.Member=None):
        if not i.guild:
            return await i.response.send_message("Start games inside a server.",ephemeral=True)
        # Acknowledge immediately: database round-trips can exceed Discord's 3s deadline.
        await i.response.defer(thinking=True)
        try:
            r=await self.db(self.create_db,i.guild.id,i.channel.id,i.user.id,kind,opponent.id if opponent else None)
            if r.get("error"):
                return await i.followup.send(r["error"],ephemeral=True)
            row=await self.db(self.getrow,r["id"])
            msg=await i.followup.send(embed=_embed(row),view=LobbyView(self,r["id"]),wait=True)
            await self.db(self.setmsg,r["id"],msg.id)
        except Exception:
            log.exception("Failed to create game lobby kind=%s guild=%s user=%s",kind,i.guild.id,i.user.id)
            await i.followup.send("I couldn't create that game lobby. Please try again in a moment.",ephemeral=True)

    async def create_chess(self,i: discord.Interaction,opponent:discord.Member):
        await self.create_for(i,"chess",opponent)
    async def create_connect4(self,i: discord.Interaction,opponent:discord.Member):
        await self.create_for(i,"connect4",opponent)
    async def create_dungeon(self,i: discord.Interaction):
        await self.create_for(i,"dungeon")
    async def create_spy(self,i: discord.Interaction):
        await self.create_for(i,"spy")
    async def create_escape(self,i: discord.Interaction):
        await self.create_for(i,"escape")
    async def create_treasure(self,i: discord.Interaction):
        await self.create_for(i,"treasure")

    async def leaderboard_for(self,i: discord.Interaction,kind:str):
        if not i.guild_id:return await i.response.send_message("Use game leaderboards inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def read():
            with SessionLocal() as db:
                return db.query(GameStat).filter_by(guild_id=i.guild_id,game_type=kind).order_by(GameStat.wins.desc(),GameStat.xp.desc()).limit(10).all()
        rows=await self.db(read)
        lines=[f"{n}. <@{x.user_id}> — {x.wins} wins / {x.played} played / {x.xp} XP" for n,x in enumerate(rows,1)]
        await i.followup.send(embed=discord.Embed(title=f"WoodsClub {kind.title()} Leaderboard",description="\n".join(lines) or "No results yet.",color=0xD6AD55),ephemeral=True)
    async def leaderboard_chess(self,i: discord.Interaction): await self.leaderboard_for(i,"chess")
    async def leaderboard_connect4(self,i: discord.Interaction): await self.leaderboard_for(i,"connect4")
    async def leaderboard_dungeon(self,i: discord.Interaction): await self.leaderboard_for(i,"dungeon")
    async def leaderboard_spy(self,i: discord.Interaction): await self.leaderboard_for(i,"spy")
    async def leaderboard_escape(self,i: discord.Interaction): await self.leaderboard_for(i,"escape")
    async def leaderboard_treasure(self,i: discord.Interaction): await self.leaderboard_for(i,"treasure")
    def setmsg(self,gid,mid):
        with SessionLocal() as db:
            row=db.get(GameSession,gid)
            if row: row.state={**(row.state or {}),"message_id":mid};db.commit()
    def getrow(self,gid):
        with SessionLocal() as db:return db.get(GameSession,gid)
    async def _join(self,gid,uid,guild_id=None):
        def op():
            with SessionLocal() as db:
                r=db.get(GameSession,gid)
                if not r or (guild_id is not None and r.guild_id!=guild_id) or r.status!="lobby":return "Lobby is closed or belongs to another server."
                if uid in r.players:return "You already joined."
                if len(r.players)>=MAX[r.game_type]:return "Lobby is full."
                r.players=list(r.players)+[uid]
                if r.game_type=="dungeon":r.state={**r.state,"hp":{**r.state.get("hp",{}),str(uid):100}}
                db.commit();return "Joined the game!"
        return await self.db(op)
    async def _start(self,gid,uid,guild_id=None):
        def op():
            with SessionLocal() as db:
                r=db.get(GameSession,gid)
                if not r or (guild_id is not None and r.guild_id!=guild_id) or r.status!="lobby":return {"error":"Lobby is closed or belongs to another server."}
                if r.host_id!=uid:return {"error":"Only the host can start."}
                if len(r.players)<MIN[r.game_type]:return {"error":f"Need at least {MIN[r.game_type]} players."}
                if r.game_type=="spy":
                    s=dict(r.state);s.update(spy=random.choice(r.players),word=random.choice(["Forest","Galaxy","Dragon","Castle","Ocean","Phoenix"]),round="clues");r.state=s
                r.status="active";db.commit();return {"ok":True,"kind":r.game_type,"players":list(r.players),"state":dict(r.state)}
        r=await self.db(op)
        if r.get("error"):return r["error"]
        if r["kind"]=="spy":
            for uid2 in r["players"]:
                try:
                    u=await self.bot.fetch_user(uid2)
                    await u.send("You are the SPY. Blend in and identify the word." if uid2==r["state"]["spy"] else "Secret word: "+r["state"]["word"]+". Give a subtle clue.")
                except (discord.Forbidden,discord.HTTPException):pass
        return "Game started! Spy roles/word were sent by DM where possible."
    async def refresh(self,msg,gid):
        try:
            row=await self.db(self.getrow,gid)
            if row:await msg.edit(embed=_embed(row),view=LobbyView(self,gid) if row.status=="lobby" else ChessBoardView(self,gid,row) if row.game_type=="chess" and row.status=="active" else ConnectFourView(self,gid) if row.game_type=="connect4" and row.status=="active" else None)
        except (discord.NotFound,discord.Forbidden,discord.HTTPException):pass
    async def join(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        result=await self._join(gid,i.user.id,i.guild_id)
        await i.followup.send(result,ephemeral=True)
        row=await self.db(self.getrow,gid)
        if row and row.guild_id==i.guild_id and row.state.get("message_id"):
            try:
                message=await i.channel.fetch_message(row.state["message_id"])
                await self.refresh(message,gid)
            except (discord.NotFound,discord.Forbidden,discord.HTTPException):
                log.warning("Could not refresh lobby after slash join; game=%s",gid)
    async def start(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        msg=await self._start(gid,i.user.id,i.guild_id);await i.followup.send(msg,ephemeral=True)
        row=await self.db(self.getrow,gid)
        if row and row.state.get("message_id"):
            try:
                game_message=await i.channel.fetch_message(row.state["message_id"])
                await self.refresh(game_message,gid)
            except (discord.NotFound,discord.Forbidden,discord.HTTPException):pass
    def active(self,db,gid,guild,kind=None):
        r=db.get(GameSession,gid)
        return r if r and r.guild_id==guild and r.status=="active" and (kind is None or r.game_type==kind) else None
    async def role(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"spy")
                if not r or i.user.id not in r.players:return "Active Spy game/player not found."
                s=r.state or {}
                return "You are the SPY. Blend in and try to identify the secret word." if i.user.id==s.get("spy") else "Your secret word is: "+str(s.get("word","unknown"))
        await i.followup.send(await self.db(op),ephemeral=True)
    async def attack(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"dungeon")
                if not r or i.user.id not in r.players:return {"error":"Active raid/player not found."}
                s=dict(r.state);hp=dict(s["hp"])
                if hp.get(str(i.user.id),0)<=0:return {"error":"Your HP is depleted."}
                damage=random.randint(14,25);incoming=random.randint(7,15);s["boss_hp"]=max(0,s["boss_hp"]-damage);hp[str(i.user.id)]=max(0,hp[str(i.user.id)]-incoming);s["hp"]=hp
                r.state=s
                if s["boss_hp"]==0:_finish(db,r,r.players)
                elif all(v<=0 for v in hp.values()):_finish(db,r,[])
                else:r.state=s
                db.commit();return {"damage":damage,"incoming":incoming,"hp":hp[str(i.user.id)],"boss":s["boss_hp"],"done":r.status=="finished"}
        r=await self.db(op)
        if r.get("error"):return await i.followup.send(r["error"],ephemeral=True)
        await i.followup.send(f"You dealt {r['damage']} damage and took {r['incoming']}. Your HP: {r['hp']} • Boss HP: {r['boss']}. "+("Raid finished!" if r["done"] else ""),ephemeral=True)
    async def clue(self,i: discord.Interaction,gid:int,clue:str):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"spy")
                if not r or i.user.id not in r.players:return "Spy game/player not found."
                s=dict(r.state);clues=dict(s.get("clues",{}))
                if i.user.id==s["spy"]:return "You are the spy; wait for clues."
                if str(i.user.id) in clues:return "You already submitted a clue."
                clues[str(i.user.id)]=clue[:80];s["clues"]=clues;r.state=s;db.commit();return "Clue submitted."
        result=await self.db(op)
        await i.followup.send(result,ephemeral=True)
        if result=="Clue submitted." and i.channel:
            await i.channel.send(f"🗣️ {i.user.mention}: {clue[:80]}", allowed_mentions=discord.AllowedMentions.none())
    async def vote(self,i: discord.Interaction,gid:int,target:discord.Member):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"spy")
                if not r or i.user.id not in r.players or target.id not in r.players or target.id==i.user.id:return {"error":"Choose another player in your Spy game."}
                s=dict(r.state);votes=dict(s.get("votes",{}));votes[str(i.user.id)]=target.id;s["votes"]=votes
                result=None
                if len(votes)==len(r.players):
                    counts={}
                    for v in votes.values():counts[v]=counts.get(v,0)+1
                    top=max(counts.values());leaders=[player for player,total in counts.items() if total==top]
                    caught=leaders[0] if len(leaders)==1 else None;spy=s["spy"]
                    winners=[p for p in r.players if p!=spy] if caught==spy else [spy]
                    _finish(db,r,winners)
                    result=f"Spy was <@{spy}>. Secret word: {s['word']}."+( " The vote was tied; the spy escaped." if caught is None else "")
                r.state=s;db.commit();return {"count":len(votes),"total":len(r.players),"result":result}
        r=await self.db(op)
        if r.get("error"):return await i.followup.send(r["error"],ephemeral=True)
        await i.followup.send(f"Vote recorded ({r['count']}/{r['total']}). "+(r["result"] or ""),ephemeral=True)
    async def solve(self,i: discord.Interaction,gid:int,answer:str):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"escape")
                if not r or i.user.id not in r.players:return {"error":"Escape Room/player not found."}
                s=dict(r.state)
                if answer.strip().casefold()!=s["answer"]:return {"error":"Not quite. Try again with your team."}
                if s["room"]==3:_finish(db,r,r.players);msg="Escaped all three rooms! Rewards granted."
                else:
                    q,a=random.choice([x for x in RIDDLES if x[1]!=s["answer"]]);s.update(room=s["room"]+1,riddle=q,answer=a,hints=0);r.state=s;msg=f"Room cleared! Next room: {s['room']}/3."
                db.commit();return {"message":msg}
        r=await self.db(op);await i.followup.send(r.get("error") or r["message"],ephemeral=True)
    async def hint(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"escape")
                if not r or i.user.id not in r.players:return {"error":"Escape Room/player not found."}
                s=dict(r.state)
                if s.get("hints"):return {"error":"Your team already used this room's hint."}
                s["hints"]=1;r.state=s;db.commit();return {"hint":s["answer"][0].upper()+"…"}
        r=await self.db(op);await i.followup.send(r.get("error") or "Hint: "+r["hint"],ephemeral=True)
    async def explore(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,i.guild_id,"treasure")
                if not r or i.user.id not in r.players:return {"error":"Treasure Hunt/player not found."}
                s=dict(r.state);s["round"]+=1;found=random.random()<.62
                if found:s["finds"]+=1
                msg=f"Round {s['round']}/5: "+(random.choice(TREASURES) if found else "Empty trail")+f". Finds: {s['finds']}."
                if s["round"]==5:
                    if s["finds"]>=2:_finish(db,r,r.players);msg+=" Expedition won! Rewards granted."
                    else:_finish(db,r,[]);msg+=" Expedition failed."
                else:r.state=s
                db.commit();return {"message":msg}
        r=await self.db(op);await i.followup.send(r.get("error") or r["message"],ephemeral=True)
    async def _move(self,gid,guild,uid,move):
        return await self.move_logic(gid,guild,uid,move)
    async def move_logic(self,gid,guild,uid,move):
        def op():
            with SessionLocal() as db:
                r=self.active(db,gid,guild)
                if not r or r.game_type not in ("chess","connect4") or uid not in r.players:return {"error":"Active match/player not found."}
                s=dict(r.state)
                if r.game_type=="chess":
                    b=chess.Board(s["fen"]);expected=s["white"] if b.turn else s["black"]
                    if uid!=expected:return {"error":"It is not your turn."}
                    try:m=chess.Move.from_uci(move.strip().lower())
                    except ValueError:return {"error":"Use UCI notation such as e2e4."}
                    if m not in b.legal_moves:return {"error":"Illegal move."}
                    san=b.san(m);b.push(m);s["fen"]=b.fen();msg="Move: "+san
                    if b.is_game_over():
                        result=b.result()
                        r.state=s
                        if result=="1-0":_finish(db,r,[s["white"]])
                        elif result=="0-1":_finish(db,r,[s["black"]])
                        else:
                            for p in r.players:
                                st=db.get(GameStat,(r.guild_id,p,"chess")) or GameStat(guild_id=r.guild_id,user_id=p,game_type="chess",played=0,wins=0,losses=0,draws=0,xp=0);st.played+=1;st.draws+=1;db.add(st)
                            r.status="finished"
                        msg+=" • Match ended: "+result
                    else:r.state=s
                else:
                    col=int(move)-1 if str(move).isdigit() else -1
                    token=1 if uid==s["red"] else 2
                    if col not in range(7):return {"error":"Choose a column from 1 to 7."}
                    if token!=s["turn"]:return {"error":"It is not your turn."}
                    b=s["board"];rr=next((x for x in range(5,-1,-1) if b[x][col]==0),None)
                    if rr is None:return {"error":"That column is full."}
                    b[rr][col]=token;msg=_board4(b)
                    if _won4(b,token):r.state=s;_finish(db,r,[uid]);msg+="\nYou won! Rewards granted."
                    elif all(b[0][x] for x in range(7)):
                        r.status="finished"
                        for p in r.players:
                            st=db.get(GameStat,(r.guild_id,p,"connect4")) or GameStat(guild_id=r.guild_id,user_id=p,game_type="connect4",played=0,wins=0,losses=0,draws=0,xp=0);st.played+=1;st.draws+=1;db.add(st)
                        msg+="\nDraw!"
                    else:s["turn"]=2 if token==1 else 1;r.state=s
                db.commit();return {"message":msg}
        r=await self.db(op);return r.get("error") or r["message"]
    async def move(self,i: discord.Interaction,gid:int,move:str):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        msg=await self.move_logic(gid,i.guild_id,i.user.id,move)
        await i.followup.send(msg,ephemeral=True)
        row=await self.db(self.getrow,gid)
        if row and row.state.get("message_id"):
            try:
                game_message=await i.channel.fetch_message(row.state["message_id"])
                await self.refresh(game_message,gid)
            except (discord.NotFound,discord.Forbidden,discord.HTTPException):pass
    async def board(self,i: discord.Interaction,gid:int):
        if not i.guild_id:return await i.response.send_message("Use game commands inside a server.",ephemeral=True)
        await i.response.defer(ephemeral=True,thinking=True)
        row=await self.db(self.getrow,gid)
        if not row or row.guild_id!=i.guild_id:return await i.followup.send("Game not found.",ephemeral=True)
        view=ChessBoardView(self,gid,row) if row.game_type=="chess" and row.status=="active" else ConnectFourView(self,gid) if row.game_type=="connect4" and row.status=="active" else None
        await i.followup.send(embed=_embed(row),view=view,ephemeral=True)

async def setup(bot):
    await bot.add_cog(GamesCog(bot))
