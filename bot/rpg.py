import asyncio
import random
import logging
from datetime import datetime, timezone, timedelta
from sqlalchemy import text


import discord
from discord import app_commands

from database.core import SessionLocal, engine

logger = logging.getLogger("woodsclub.rpg")

# Serialize attacks for each event so concurrent button clicks cannot overwrite
# each other or publish stale, out-of-order boss HP embeds.
_boss_attack_locks = {}

async def _ack_hunt_interaction(interaction):
    """Acknowledge a hunt button quickly and safely; expired Discord tokens cannot be used."""
    try:
        if not interaction.response.is_done():
            await interaction.response.defer()
        return True
    except discord.NotFound as exc:
        if getattr(exc, "code", None) == 10062:
            data = getattr(interaction, "data", {}) or {}
            logger.warning(
                "Hunt button interaction expired before acknowledgement | user_id=%s custom_id=%s",
                getattr(interaction.user, "id", None), data.get("custom_id"),
            )
            return False
        raise
from database.models import (
    EconomyAccount, InventoryItem, ShopItem, RPGProfile, RPGInventory, RPGLoadout, RPGBattle,
    RPGBoss, RPGBossContribution, RPGQuestState,
)

HUNT_COOLDOWN = 30
MAX_LEVEL = 200

MONSTERS = [
    ("shadow_wolf","🐺","Shadow Wolf",1,420,75,35,80,120,(("wolf_fang",1,4),("raw_meat",1,3))),
    ("ember_fox","🦊","Ember Fox",3,560,95,45,120,180,(("ember_shard",1,3),("raw_meat",1,3))),
    ("venom_scorpion","🦂","Venom Scorpion",6,780,125,70,180,280,(("venom_stinger",1,3),("toxic_gland",1,2))),
    ("dark_mage","🧙","Dark Mage",10,1050,170,90,260,420,(("arcane_core",1,2),("mana_crystal",1,3))),
    ("ancient_beast","🦖","Ancient Beast",16,1500,230,120,380,650,(("ancient_scale",1,3),("beast_claw",1,3))),
    ("demon_knight","👹","Demon Knight",24,2200,310,165,560,950,(("demon_core",1,2),("cursed_steel",1,3))),
    ("crystal_dragon","🐉","Crystal Dragon",35,3600,460,240,900,1600,(("dragon_scale",1,3),("crystal_heart",1,2))),
    ("void_titan","🌌","Void Titan",50,6000,680,360,1500,3000,(("void_fragment",1,3),("titan_core",1,2))),
    ("dire_mammoth","🦣","Dire Mammoth",60,8200,760,410,2100,4200,(("mammoth_tusk",1,3),("frozen_hide",1,3))),
    ("storm_roc","🦅","Storm Roc",70,10500,880,470,2800,5600,(("storm_feather",2,4),("sky_crystal",1,3))),
    ("abyssal_kraken","🦑","Abyssal Kraken",80,14000,1020,560,3800,7600,(("kraken_ink",2,4),("abyssal_pearl",1,3))),
    ("infernal_behemoth","🔥","Infernal Behemoth",90,18500,1190,650,5200,10500,(("infernal_core",1,3),("molten_plate",2,4))),
    ("celestial_chimera","🦁","Celestial Chimera",100,24000,1380,760,7500,15000,(("celestial_fang",1,3),("star_essence",1,3))),
    ("forest_boar","🐗","Forest Boar",2,480,82,38,90,140,(("wolf_fang",1,2),("raw_meat",1,3))),
    ("wild_bear","🐻","Wild Bear",4,720,110,55,140,220,(("raw_meat",2,4),("beast_claw",1,2))),
    ("iron_jaw_wolf","🐺","Ironjaw Wolf",8,980,145,75,220,340,(("wolf_fang",2,4),("ember_shard",1,2))),
    ("frost_troll","🧌","Frost Troll",12,1350,190,100,320,500,(("frozen_hide",1,2),("ancient_scale",1,2))),
    ("mountain_ogre","👹","Mountain Ogre",15,1750,245,130,450,720,(("beast_claw",2,4),("cursed_steel",1,2))),
]
# Harden the complete legacy catalogue without changing its identities or loot.
MONSTERS = [
    (m[0],m[1],m[2],m[3],int(m[4]*1.35),int(m[5]*1.25),int(m[6]*1.20),
     int(m[7]*1.25),int(m[8]*1.15),m[9]) for m in MONSTERS
]
MONSTERS += [
    ("abyss_knight","🗡️","Abyss Knight",101,28500,1480,620,28000,18000,(("abyss_iron",2,4),("soul_ash",1,3))),
    ("blood_reaper","☠️","Blood Reaper",106,30000,1560,660,31000,19500,(("reaper_scythe",1,2),("soul_ash",2,4))),
    ("shadow_colossus","🌑","Shadow Colossus",111,32500,1640,700,34000,21000,(("abyss_iron",2,5),("void_heart",1,2))),
    ("ancient_hydra","🐍","Ancient Hydra",116,35000,1720,740,37000,23000,(("hydra_scale",2,4),("void_heart",1,3))),
    ("death_warden","💀","Death Warden",121,38000,1810,780,41000,25000,(("reaper_scythe",2,4),("soul_ash",2,5))),
    ("frost_emperor","❄️","Frost Emperor",126,40500,1900,820,45000,27500,(("glacier_core",1,3),("hydra_scale",1,3))),
    ("infernal_dragon","🐲","Infernal Dragon",131,43000,1990,860,49000,30000,(("dragonfire_gem",1,3),("abyss_iron",2,4))),
    ("soul_devourer","👁️","Soul Devourer",136,45500,2080,900,53000,32500,(("soul_ash",2,5),("void_heart",1,3))),
    ("void_serpent","🐉","Void Serpent",141,48000,2170,940,57000,35000,(("void_heart",2,4),("hydra_scale",2,4))),
    ("titan_overlord","👑","Titan Overlord",146,51000,2260,980,62000,38000,(("titan_sigil",1,3),("glacier_core",1,3))),
    ("chaos_destroyer","💥","Chaos Destroyer",151,53500,2350,1020,67000,41000,(("chaos_core",1,3),("titan_sigil",1,2))),
    ("abyss_monarch","🦇","Abyss Monarch",156,56000,2440,1060,72000,44000,(("abyss_iron",3,5),("void_heart",2,4))),
    ("eternal_phoenix","🔥","Eternal Phoenix",161,59000,2530,1100,78000,48000,(("phoenix_ember",1,3),("dragonfire_gem",1,3))),
    ("nightmare_king","👹","Nightmare King",166,62000,2620,1140,84000,52000,(("nightmare_essence",1,3),("chaos_core",1,3))),
    ("world_devourer","🌍","World Devourer",171,65000,2710,1180,90000,56000,(("world_shard",1,3),("titan_sigil",1,3))),
    ("primordial_beast","🦖","Primordial Beast",176,68000,2800,1220,97000,60000,(("primordial_core",1,3),("nightmare_essence",1,3))),
    ("godslayer","⚔️","Godslayer",181,71000,2890,1260,104000,65000,(("godsteel",1,3),("world_shard",1,3))),
    ("oblivion_dragon","🐉","Oblivion Dragon",186,74500,2980,1300,112000,70000,(("oblivion_scale",1,3),("primordial_core",1,3))),
    ("apocalypse_titan","☄️","Apocalypse Titan",191,78000,3070,1340,120000,76000,(("apocalypse_core",1,3),("godsteel",1,3))),
    ("eternal_devourer","🌌","The Eternal Devourer",200,85000,3200,1400,135000,90000,(("eternal_fragment",1,2),("oblivion_scale",2,4))),
]
MONSTERS += [
    ("rift_stalker","🌀","Rift Stalker",102,90000,3300,1450,145000,95000,(("eternal_fragment",1,3),("abyss_iron",2,4))),
    ("obsidian_wyrm","🐲","Obsidian Wyrm",103,91750,3354,1474,147100,96800,(("apocalypse_core",1,3),("soul_ash",2,4))),
    ("plague_archon","☣️","Plague Archon",105,93500,3408,1498,149200,98600,(("oblivion_scale",1,3),("void_heart",2,4))),
    ("thunder_mauler","⚡","Thunder Mauler",106,95250,3462,1522,151300,100400,(("godsteel",1,3),("hydra_scale",2,4))),
    ("sanguine_matriarch","🩸","Sanguine Matriarch",108,97000,3516,1546,153400,102200,(("primordial_core",1,3),("glacier_core",2,4))),
    ("crystal_harbinger","💎","Crystal Harbinger",109,98750,3570,1570,155500,104000,(("world_shard",1,3),("dragonfire_gem",2,4))),
    ("dread_howler","🐺","Dread Howler",111,100500,3624,1594,157600,105800,(("nightmare_essence",1,3),("abyss_iron",2,4))),
    ("magma_tyrant","🌋","Magma Tyrant",113,102250,3678,1618,159700,107600,(("phoenix_ember",1,3),("soul_ash",2,4))),
    ("spectral_leviathan","👻","Spectral Leviathan",114,104000,3732,1642,161800,109400,(("chaos_core",1,3),("void_heart",2,4))),
    ("runebound_golem","🗿","Runebound Golem",116,105750,3786,1666,163900,111200,(("titan_sigil",1,3),("hydra_scale",2,4))),
    ("tempest_seraph","🌪️","Tempest Seraph",117,107500,3840,1690,166000,113000,(("eternal_fragment",1,3),("glacier_core",2,4))),
    ("venom_crowned_queen","👑","Venom-Crowned Queen",119,109250,3894,1714,168100,114800,(("apocalypse_core",1,3),("dragonfire_gem",2,4))),
    ("ironclad_behemoth","🛡️","Ironclad Behemoth",121,111000,3948,1738,170200,116600,(("oblivion_scale",1,3),("abyss_iron",2,4))),
    ("starfall_hydra","🌠","Starfall Hydra",122,112750,4002,1762,172300,118400,(("godsteel",1,3),("soul_ash",2,4))),
    ("abyssal_oracle","🔮","Abyssal Oracle",124,114500,4056,1786,174400,120200,(("primordial_core",1,3),("void_heart",2,4))),
    ("soulforge_giant","⚒️","Soulforge Giant",125,116250,4110,1810,176500,122000,(("world_shard",1,3),("hydra_scale",2,4))),
    ("glacial_executioner","🧊","Glacial Executioner",127,118000,4164,1834,178600,123800,(("nightmare_essence",1,3),("glacier_core",2,4))),
    ("emberstorm_queen","🔥","Emberstorm Queen",129,119750,4218,1858,180700,125600,(("phoenix_ember",1,3),("dragonfire_gem",2,4))),
    ("hollow_king","🎭","Hollow King",130,121500,4272,1882,182800,127400,(("chaos_core",1,3),("abyss_iron",2,4))),
    ("rift_chimera","🦁","Rift Chimera",132,123250,4326,1906,184900,129200,(("titan_sigil",1,3),("soul_ash",2,4))),
    ("moonfang_alpha","🌙","Moonfang Alpha",133,125000,4380,1930,187000,131000,(("eternal_fragment",1,3),("void_heart",2,4))),
    ("sunscourge_drake","☀️","Sunscourge Drake",135,126750,4434,1954,189100,132800,(("apocalypse_core",1,3),("hydra_scale",2,4))),
    ("graveborn_colossus","⚰️","Graveborn Colossus",136,128500,4488,1978,191200,134600,(("oblivion_scale",1,3),("glacier_core",2,4))),
    ("stormglass_dragon","🌩️","Stormglass Dragon",138,130250,4542,2002,193300,136400,(("godsteel",1,3),("dragonfire_gem",2,4))),
    ("cursed_empress","🕷️","Cursed Empress",140,132000,4596,2026,195400,138200,(("primordial_core",1,3),("abyss_iron",2,4))),
    ("warped_behemoth","🧬","Warped Behemoth",141,133750,4650,2050,197500,140000,(("world_shard",1,3),("soul_ash",2,4))),
    ("nightveil_assassin","🥷","Nightveil Assassin",143,135500,4704,2074,199600,141800,(("nightmare_essence",1,3),("void_heart",2,4))),
    ("ashen_dreadlord","🌫️","Ashen Dreadlord",144,137250,4758,2098,201700,143600,(("phoenix_ember",1,3),("hydra_scale",2,4))),
    ("coral_deathbringer","🪸","Coral Deathbringer",146,139000,4812,2122,203800,145400,(("chaos_core",1,3),("glacier_core",2,4))),
    ("runic_leviathan","🔱","Runic Leviathan",148,140750,4866,2146,205900,147200,(("titan_sigil",1,3),("dragonfire_gem",2,4))),
    ("bloodmoon_hydra","🌕","Bloodmoon Hydra",149,142500,4920,2170,208000,149000,(("eternal_fragment",1,3),("abyss_iron",2,4))),
    ("cataclysm_wyvern","🐉","Cataclysm Wyvern",151,144250,4974,2194,210100,150800,(("apocalypse_core",1,3),("soul_ash",2,4))),
    ("frostbite_overlord","🥶","Frostbite Overlord",152,146000,5028,2218,212200,152600,(("oblivion_scale",1,3),("void_heart",2,4))),
    ("chaos_archfiend","😈","Chaos Archfiend",154,147750,5082,2242,214300,154400,(("godsteel",1,3),("hydra_scale",2,4))),
    ("voidglass_sentinel","🪞","Voidglass Sentinel",156,149500,5136,2266,216400,156200,(("primordial_core",1,3),("glacier_core",2,4))),
    ("soulstorm_reaper","🌪️","Soulstorm Reaper",157,151250,5190,2290,218500,158000,(("world_shard",1,3),("dragonfire_gem",2,4))),
    ("dreadmaw_ancient","🦈","Dreadmaw Ancient",159,153000,5244,2314,220600,159800,(("nightmare_essence",1,3),("abyss_iron",2,4))),
    ("inferno_warden","🚩","Inferno Warden",160,154750,5298,2338,222700,161600,(("phoenix_ember",1,3),("soul_ash",2,4))),
    ("celestial_basilisk","🦎","Celestial Basilisk",162,156500,5352,2362,224800,163400,(("chaos_core",1,3),("void_heart",2,4))),
    ("thunder_crowned_titan","⚡","Thunder-Crowned Titan",164,158250,5406,2386,226900,165200,(("titan_sigil",1,3),("hydra_scale",2,4))),
    ("platinum_dragon","🐲","Platinum Dragon",165,160000,5460,2410,229000,167000,(("eternal_fragment",1,3),("glacier_core",2,4))),
    ("eclipse_phantom","🌘","Eclipse Phantom",167,161750,5514,2434,231100,168800,(("apocalypse_core",1,3),("dragonfire_gem",2,4))),
    ("worldroot_treant","🌳","Worldroot Treant",168,163500,5568,2458,233200,170600,(("oblivion_scale",1,3),("abyss_iron",2,4))),
    ("star_eater","⭐","Star Eater",170,165250,5622,2482,235300,172400,(("godsteel",1,3),("soul_ash",2,4))),
    ("abyssfire_demon","🔥","Abyssfire Demon",171,167000,5676,2506,237400,174200,(("primordial_core",1,3),("void_heart",2,4))),
    ("crimson_juggernaut","🟥","Crimson Juggernaut",173,168750,5730,2530,239500,176000,(("world_shard",1,3),("hydra_scale",2,4))),
    ("fatebreaker_knight","⚔️","Fatebreaker Knight",175,170500,5784,2554,241600,177800,(("nightmare_essence",1,3),("glacier_core",2,4))),
    ("voidborn_matron","🕸️","Voidborn Matron",176,172250,5838,2578,243700,179600,(("phoenix_ember",1,3),("dragonfire_gem",2,4))),
    ("eternal_icewyrm","❄️","Eternal Icewyrm",178,174000,5892,2602,245800,181400,(("chaos_core",1,3),("abyss_iron",2,4))),
    ("chaos_tide_kraken","🦑","Chaos Tide Kraken",179,175750,5946,2626,247900,183200,(("titan_sigil",1,3),("soul_ash",2,4))),
    ("primordial_archon","🛐","Primordial Archon",181,177500,6000,2650,250000,185000,(("eternal_fragment",1,3),("void_heart",2,4))),
    ("oblivion_harbinger","🌌","Oblivion Harbinger",183,179250,6054,2674,252100,186800,(("apocalypse_core",1,3),("hydra_scale",2,4))),
    ("apex_dreadnought","🚀","Apex Dreadnought",184,181000,6108,2698,254200,188600,(("oblivion_scale",1,3),("glacier_core",2,4))),
    ("void_emperor","👑","Void Emperor",186,182750,6162,2722,256300,190400,(("godsteel",1,3),("dragonfire_gem",2,4))),
    ("astral_devourer","🌠","Astral Devourer",187,184500,6216,2746,258400,192200,(("primordial_core",1,3),("abyss_iron",2,4))),
    ("chaos_worldbreaker","💥","Chaos Worldbreaker",189,186250,6270,2770,260500,194000,(("world_shard",1,3),("soul_ash",2,4))),
    ("godfall_colossus","🗿","Godfall Colossus",191,188000,6324,2794,262600,195800,(("nightmare_essence",1,3),("void_heart",2,4))),
    ("nightmare_sovereign","👁️","Nightmare Sovereign",192,189750,6378,2818,264700,197600,(("phoenix_ember",1,3),("hydra_scale",2,4))),
    ("infinite_wyrm","🐉","Infinite Wyrm",194,191500,6432,2842,266800,199400,(("chaos_core",1,3),("glacier_core",2,4))),
    ("apocalypse_revenant","☄️","Apocalypse Revenant",195,193250,6486,2866,268900,201200,(("titan_sigil",1,3),("dragonfire_gem",2,4))),
    ("primordial_worldeater","🌍","Primordial Worldeater",197,195000,6540,2890,271000,203000,(("eternal_fragment",1,3),("abyss_iron",2,4))),
    ("the_last_abyss","🌑","The Last Abyss",199,196750,6594,2914,273100,204800,(("apocalypse_core",1,3),("soul_ash",2,4))),
]

# Balance XP consistently across all 100 monsters. A same-level monster awards
# half of the XP required for the player's next level, with small level differences
# naturally adjusting the reward. Existing monster identities, stats and loot stay intact.
MONSTERS = [
    (m[0],m[1],m[2],m[3],m[4],m[5],m[6],m[3]*750,m[8],m[9])
    for m in MONSTERS
]

# New endgame monsters: (ability name, trigger chance, damage multiplier, effect, effect strength).
MONSTER_ABILITIES = {
    "rift_stalker":("Rift Rend",0.22,1.45,"pierce",0.00),
    "obsidian_wyrm":("Obsidian Flame",0.26,1.25,"burn",0.12),
    "plague_archon":("Plague Bloom",0.30,1.12,"poison",0.18),
    "thunder_mauler":("Storm Overdrive",0.34,1.65,"frenzy",0.00),
    "sanguine_matriarch":("Blood Communion",0.22,1.18,"drain",0.08),
    "crystal_harbinger":("Prismatic Barrier",0.26,0.85,"shield",0.10),
    "dread_howler":("Dread Howl",0.30,1.08,"weaken",0.00),
    "magma_tyrant":("Molten Rupture",0.34,1.25,"burn",0.12),
    "spectral_leviathan":("Wraith Tide",0.22,1.18,"drain",0.08),
    "runebound_golem":("Ancient Rune",0.26,0.85,"shield",0.10),
    "tempest_seraph":("Tempest Flurry",0.30,1.65,"frenzy",0.00),
    "venom_crowned_queen":("Royal Venom",0.34,1.12,"poison",0.18),
    "ironclad_behemoth":("Fortress Stance",0.22,0.85,"shield",0.10),
    "starfall_hydra":("Meteor Heads",0.26,1.45,"pierce",0.00),
    "abyssal_oracle":("Doom Prophecy",0.30,1.08,"weaken",0.00),
    "soulforge_giant":("Soul Furnace",0.34,1.18,"drain",0.08),
    "glacial_executioner":("Permafrost Cleave",0.22,1.45,"pierce",0.00),
    "emberstorm_queen":("Cinderstorm",0.26,1.25,"burn",0.12),
    "hollow_king":("King's Dread",0.30,1.08,"weaken",0.00),
    "rift_chimera":("Triple Form Assault",0.34,1.65,"frenzy",0.00),
    "moonfang_alpha":("Lunar Feeding",0.22,1.18,"drain",0.08),
    "sunscourge_drake":("Solar Breath",0.26,1.25,"burn",0.12),
    "graveborn_colossus":("Grave Aegis",0.30,0.85,"shield",0.10),
    "stormglass_dragon":("Lightning Lance",0.34,1.45,"pierce",0.00),
    "cursed_empress":("Widow's Curse",0.22,1.12,"poison",0.18),
    "warped_behemoth":("Mutation Surge",0.26,1.65,"frenzy",0.00),
    "nightveil_assassin":("Umbral Execution",0.30,1.45,"pierce",0.00),
    "ashen_dreadlord":("Ashen Terror",0.34,1.08,"weaken",0.00),
    "coral_deathbringer":("Abyssal Toxin",0.22,1.12,"poison",0.18),
    "runic_leviathan":("Runic Carapace",0.26,0.85,"shield",0.10),
    "bloodmoon_hydra":("Bloodmoon Regrowth",0.30,1.18,"drain",0.08),
    "cataclysm_wyvern":("Cataclysmic Fire",0.34,1.25,"burn",0.12),
    "frostbite_overlord":("Absolute Zero",0.22,1.08,"weaken",0.00),
    "chaos_archfiend":("Chaos Rampage",0.26,1.65,"frenzy",0.00),
    "voidglass_sentinel":("Mirror Ward",0.30,0.85,"shield",0.10),
    "soulstorm_reaper":("Harvest Souls",0.34,1.18,"drain",0.08),
    "dreadmaw_ancient":("Rending Maw",0.22,1.45,"pierce",0.00),
    "inferno_warden":("Hellfire Brand",0.26,1.25,"burn",0.12),
    "celestial_basilisk":("Petrifying Gaze",0.30,1.08,"weaken",0.00),
    "thunder_crowned_titan":("Thunderfall",0.34,1.65,"frenzy",0.00),
    "platinum_dragon":("Platinum Scales",0.22,0.85,"shield",0.10),
    "eclipse_phantom":("Eclipse Siphon",0.26,1.18,"drain",0.08),
    "worldroot_treant":("Worldroot Renewal",0.30,0.85,"shield",0.10),
    "star_eater":("Consume Starlight",0.34,1.18,"drain",0.08),
    "abyssfire_demon":("Abyssfire Wave",0.22,1.25,"burn",0.12),
    "crimson_juggernaut":("Crimson Charge",0.26,1.65,"frenzy",0.00),
    "fatebreaker_knight":("Fate Sever",0.30,1.45,"pierce",0.00),
    "voidborn_matron":("Void Brood",0.34,1.12,"poison",0.18),
    "eternal_icewyrm":("Glacial Curse",0.22,1.08,"weaken",0.00),
    "chaos_tide_kraken":("Maelstrom",0.26,1.65,"frenzy",0.00),
    "primordial_archon":("Primordial Bulwark",0.30,0.85,"shield",0.10),
    "oblivion_harbinger":("Oblivion Feast",0.34,1.18,"drain",0.08),
    "apex_dreadnought":("Apex Breaker",0.22,1.45,"pierce",0.00),
    "void_emperor":("Emperor's Decree",0.26,1.08,"weaken",0.00),
    "astral_devourer":("Astral Consumption",0.30,1.18,"drain",0.08),
    "chaos_worldbreaker":("Worldbreaker Rampage",0.34,1.65,"frenzy",0.00),
    "godfall_colossus":("Godfall Aegis",0.22,0.85,"shield",0.10),
    "nightmare_sovereign":("Nightmare Plague",0.26,1.12,"poison",0.18),
    "infinite_wyrm":("Infinite Inferno",0.30,1.25,"burn",0.12),
    "apocalypse_revenant":("Apocalypse Rebirth",0.34,1.18,"drain",0.08),
    "primordial_worldeater":("World-Ender",0.22,1.45,"pierce",0.00),
    "the_last_abyss":("Endless Ruin",0.26,1.65,"frenzy",0.00),
}

LOOT = {
    "wolf_fang":("🦷","Wolf Fang",45),"raw_meat":("🥩","Raw Meat",30),
    "ember_shard":("🔥","Ember Shard",75),"venom_stinger":("🦂","Venom Stinger",110),
    "toxic_gland":("☠️","Toxic Gland",125),"arcane_core":("🔮","Arcane Core",180),
    "mana_crystal":("💎","Mana Crystal",150),"ancient_scale":("🐲","Ancient Scale",240),
    "beast_claw":("🦴","Beast Claw",220),"demon_core":("👁️","Demon Core",400),
    "cursed_steel":("⚙️","Cursed Steel",350),"dragon_scale":("🐉","Dragon Scale",700),
    "crystal_heart":("💠","Crystal Heart",900),"void_fragment":("🌑","Void Fragment",1200),
    "titan_core":("☄️","Titan Core",1800),
    "mammoth_tusk":("🦣","Mammoth Tusk",2200),"frozen_hide":("❄️","Frozen Hide",1900),
    "storm_feather":("🪶","Storm Feather",2600),"sky_crystal":("🌩️","Sky Crystal",3100),
    "kraken_ink":("🦑","Kraken Ink",3800),"abyssal_pearl":("🫧","Abyssal Pearl",4500),
    "infernal_core":("🔥","Infernal Core",6200),"molten_plate":("🛡️","Molten Plate",5400),
    "celestial_fang":("🌟","Celestial Fang",9000),"star_essence":("✨","Star Essence",11000),
    "abyss_iron":("⛓️","Abyss Iron",14000),"soul_ash":("🌫️","Soul Ash",15500),
    "reaper_scythe":("☠️","Reaper Scythe",18000),"void_heart":("🖤","Void Heart",22000),
    "hydra_scale":("🐍","Hydra Scale",24000),"glacier_core":("🧊","Glacier Core",27000),
    "dragonfire_gem":("🔥","Dragonfire Gem",30000),"titan_sigil":("🔱","Titan Sigil",34000),
    "chaos_core":("💥","Chaos Core",38000),"phoenix_ember":("🪶","Phoenix Ember",42000),
    "nightmare_essence":("🌑","Nightmare Essence",46000),"world_shard":("🌍","World Shard",52000),
    "primordial_core":("💠","Primordial Core",60000),"godsteel":("⚔️","Godsteel",68000),
    "oblivion_scale":("🐲","Oblivion Scale",76000),"apocalypse_core":("☄️","Apocalypse Core",85000),
    "eternal_fragment":("✨","Eternal Fragment",100000),
}
EQUIPMENT = {
    # key: emoji, name, slot, required_level, ATK, DEF, SPD, passive ability
    "rust_sword":("🗡️","Rust Sword","weapon",1,25,0,0,"Rage • +8% ATK"),
    "iron_blade":("⚔️","Iron Blade","weapon",5,55,0,3,"Tempered • +10% ATK"),
    "flame_katana":("🔥","Flame Katana","weapon",10,95,0,8,"Inferno • +12% ATK"),
    "shadow_blade":("🌑","Shadow Blade","weapon",15,135,0,14,"Assassin • +8% SPD"),
    "frost_reaver":("❄️","Frost Reaver","weapon",25,205,0,10,"Frostbite • +12% DEF"),
    "dragon_slayer":("🐉","Dragon Slayer","weapon",35,320,0,18,"Dragon Fury • +15% ATK"),
    "void_edge":("🌌","Void Edge","weapon",50,500,0,28,"Void Rend • +18% ATK"),
    "leather_armor":("🥋","Leather Armor","armor",1,0,35,2,"Lightweight • +5% SPD"),
    "iron_armor":("🛡️","Iron Armor","armor",5,0,70,-2,"Fortified • +10% DEF"),
    "flame_armor":("🔥","Flame Armor","armor",10,0,110,0,"Heatguard • +8% HP"),
    "shadow_armor":("🥷","Shadow Armor","armor",15,0,155,12,"Evasion • +10% SPD"),
    "frost_armor":("❄️","Frost Armor","armor",25,0,230,5,"Iceguard • +15% DEF"),
    "dragon_armor":("🐲","Dragon Armor","armor",35,0,360,8,"Dragonhide • +12% HP"),
    "swift_charm":("💨","Swift Charm","accessory",5,15,10,35,"Haste • +12% SPD"),
    "warrior_amulet":("🏅","Warrior Amulet","accessory",15,55,55,10,"Valor • +8% ATK"),
    "phoenix_ring":("💍","Phoenix Ring","accessory",25,80,80,18,"Rebirth • +10% HP"),
    "void_pendant":("🔮","Void Pendant","accessory",40,145,100,25,"Singularity • +10% ATK"),
    "wolf_companion":("🐺","Wolf Companion","pet",1,18,8,18,"Pack Hunter • +8% ATK"),
    "ember_fox_pet":("🦊","Ember Fox","pet",10,35,10,25,"Emberheart • +10% ATK"),
    "guardian_turtle":("🐢","Guardian Turtle","pet",20,20,70,5,"Shellguard • +12% DEF"),
    "phoenix_pet":("🔥","Phoenix","pet",30,65,35,20,"Phoenix Blessing • +10% HP"),
    "lucky_owl":("🦉","Lucky Owl","pet",40,35,25,45,"Fortune • +12% SPD"),
    "void_dragonling":("🐲","Void Dragonling","pet",50,120,70,40,"Voidborn • +15% ATK"),
    "astral_edge":("🌠","Astral Edge","weapon",101,720,0,55,"Star Rend • +18% ATK"),
    "abyssal_greatsword":("🗡️","Abyssal Greatsword","weapon",125,880,0,48,"Abyss Break • +20% ATK"),
    "worldsplitter":("🌍","Worldsplitter","weapon",150,1080,0,65,"World Cleaver • +22% ATK"),
    "godfall_blade":("⚔️","Godfall Blade","weapon",175,1320,0,80,"Godfall • +25% ATK"),
    "infinity_reaver":("♾️","Infinity Reaver","weapon",200,1650,0,100,"Infinite Edge • +28% ATK"),
    "astral_plate":("🌌","Astral Plate","armor",101,0,780,30,"Astral Guard • +18% DEF"),
    "abyssal_carapace":("🖤","Abyssal Carapace","armor",125,0,950,38,"Abyss Shell • +20% DEF"),
    "worldroot_armor":("🌳","Worldroot Armor","armor",150,0,1180,48,"Living Armor • +22% HP"),
    "godforged_aegis":("🛡️","Godforged Aegis","armor",175,0,1450,60,"Divine Aegis • +25% DEF"),
    "infinity_regalia":("👑","Infinity Regalia","armor",200,0,1800,75,"Eternal Ward • +28% HP"),
    # Prestige armors: no level requirement; their extreme WC prices are the gate.
    "sovereign_armor":("🏵️","Sovereign Celestial Armor","armor",0,1800,2600,110,"Sovereign Core • +60% HP and +35% ATK"),
    "eternity_armor":("♾️","Eternity Overlord Armor","armor",0,2800,4200,145,"Eternity Core • +90% HP and +50% ATK"),
    "transcendent_armor":("🌌","Transcendent God Armor","armor",0,4500,6800,190,"Transcendent Core • +130% HP and +75% ATK"),
    "starheart_pendant":("💫","Starheart Pendant","accessory",101,220,180,65,"Starheart • +15% ATK"),
    "eclipse_crown":("🌘","Eclipse Crown","accessory",125,300,240,80,"Eclipse • +15% SPD"),
    "worldsoul_ring":("💍","Worldsoul Ring","accessory",150,380,320,95,"Worldsoul • +18% HP"),
    "fateweaver_charm":("🧿","Fateweaver Charm","accessory",175,480,390,120,"Fateweave • +20% ATK"),
    "infinity_sigil":("♾️","Infinity Sigil","accessory",200,620,500,150,"Infinity • +22% DEF"),
    "astral_fox":("🦊","Astral Fox","pet",101,220,130,100,"Astral Bond • +15% SPD"),
    "abyssal_drake":("🐲","Abyssal Drake","pet",125,330,210,125,"Abyss Bond • +18% ATK"),
    "worldturtle":("🐢","Worldturtle","pet",150,260,420,75,"Worldshell • +20% DEF"),
    "phoenix_sovereign":("🔥","Phoenix Sovereign","pet",175,480,330,160,"Sovereign Rebirth • +20% HP"),
    "infinity_wyrmling":("🐉","Infinity Wyrmling","pet",200,650,450,210,"Infinity Bond • +25% ATK"),
}
# Short lore shown in the equipment catalogue and full shop item description.
EQUIPMENT_DESCRIPTIONS = {
    "rust_sword":"A worn starter blade. Reliable for learning the basics of combat.",
    "iron_blade":"A balanced iron weapon with a sturdier edge and improved striking power.",
    "flame_katana":"A heated katana that channels fire into fast, aggressive attacks.",
    "shadow_blade":"A lightweight blade built for swift strikes and agile hunters.",
    "frost_reaver":"A cold-forged weapon that weakens foes and reinforces its wielder.",
    "dragon_slayer":"A heavy dragon-forged sword made to bring down powerful beasts.",
    "void_edge":"A weapon infused with void energy, designed for devastating endgame hunts.",
    "astral_edge":"A star-tempered blade that focuses astral power into precise, brutal strikes.",
    "abyssal_greatsword":"A massive abyss-forged sword that tears through heavily defended enemies.",
    "worldsplitter":"A legendary cleaver carrying enough force to split the battlefield.",
    "godfall_blade":"A divine weapon forged to challenge the strongest creatures.",
    "infinity_reaver":"An ultimate blade whose boundless power makes it a pinnacle weapon.",
    "leather_armor":"Light leather protection for new adventurers who value mobility.",
    "iron_armor":"Solid iron plating that offers dependable protection in early hunts.",
    "flame_armor":"Heat-resistant armor that surrounds its wearer with a protective flame.",
    "shadow_armor":"Dark, flexible armor made for hunters who rely on speed and evasion.",
    "frost_armor":"Frostbound plating that hardens the wearer against incoming attacks.",
    "dragon_armor":"Dragon-scale protection with exceptional vitality for dangerous hunts.",
    "astral_plate":"Astral-forged armor that channels stellar energy into strong defenses.",
    "abyssal_carapace":"A dense abyssal shell built to withstand punishing monster attacks.",
    "worldroot_armor":"Living armor grown from ancient worldroots, restoring immense vitality.",
    "godforged_aegis":"A divine defensive suit forged to endure the blows of godlike enemies.",
    "infinity_regalia":"The ultimate level-200 regalia, infused with an inexhaustible defensive force.",
    "sovereign_armor":"Prestige armor for wealthy collectors, granting immense vitality and attack power.",
    "eternity_armor":"An elite prestige set whose eternal core greatly amplifies health and damage.",
    "transcendent_armor":"The rarest prestige armor, surpassing Infinity-tier protection and offensive power.",
}

def _equipment_description(key):
    item=EQUIPMENT[key]
    requirement=f"Requires RPG level {item[3]}" if item[3]>0 else "No level requirement"
    return (
        f"{EQUIPMENT_DESCRIPTIONS.get(key, 'A unique piece of WoodsClub RPG equipment.')} "
        f"Requirement: {requirement}. "
        f"Stats: +{item[4]} ATK, +{item[5]} DEF, +{item[6]} SPD. "
        f"Ability: {item[7]}."
    )

RECIPES = {
    "rust_sword":(1,250,{"wolf_fang":4}),
    "iron_blade":(5,600,{"wolf_fang":8,"ember_shard":3}),
    "flame_katana":(10,1400,{"ember_shard":10,"venom_stinger":4}),
    "shadow_blade":(15,2200,{"toxic_gland":8,"arcane_core":4}),
    "frost_reaver":(25,4500,{"mana_crystal":10,"ancient_scale":5}),
    "dragon_slayer":(35,8500,{"dragon_scale":10,"crystal_heart":5}),
    "void_edge":(50,18000,{"void_fragment":10,"titan_core":4}),
    "leather_armor":(1,200,{"raw_meat":5}),
    "iron_armor":(5,900,{"wolf_fang":8,"ember_shard":4}),
    "flame_armor":(10,1800,{"ember_shard":10,"venom_stinger":4}),
    "shadow_armor":(15,3200,{"arcane_core":8,"ancient_scale":4}),
    "frost_armor":(25,5500,{"mana_crystal":12,"ancient_scale":8}),
    "dragon_armor":(35,11000,{"dragon_scale":14,"crystal_heart":8}),
    "swift_charm":(5,900,{"ember_shard":6,"venom_stinger":2}),
    "warrior_amulet":(15,3000,{"demon_core":4,"cursed_steel":6}),
    "phoenix_ring":(25,7000,{"crystal_heart":6,"demon_core":6}),
    "void_pendant":(40,15000,{"void_fragment":8,"titan_core":3}),
    "astral_edge":(101,108000,{"eternal_fragment":2}),
    "abyssal_greatsword":(125,168000,{"eternal_fragment":3}),
    "worldsplitter":(150,264000,{"eternal_fragment":4}),
    "godfall_blade":(175,420000,{"eternal_fragment":5}),
    "infinity_reaver":(200,720000,{"apocalypse_core":2}),
    "astral_plate":(101,102000,{"apocalypse_core":3}),
    "abyssal_carapace":(125,156000,{"apocalypse_core":4}),
    "worldroot_armor":(150,252000,{"apocalypse_core":5}),
    "godforged_aegis":(175,408000,{"oblivion_scale":2}),
    "infinity_regalia":(200,696000,{"oblivion_scale":3}),
    "starheart_pendant":(101,96000,{"oblivion_scale":4}),
    "eclipse_crown":(125,150000,{"oblivion_scale":5}),
    "worldsoul_ring":(150,240000,{"godsteel":2}),
    "fateweaver_charm":(175,396000,{"godsteel":3}),
    "infinity_sigil":(200,672000,{"godsteel":4}),
    "astral_fox":(101,114000,{"godsteel":5}),
    "abyssal_drake":(125,180000,{"primordial_core":2}),
    "worldturtle":(150,276000,{"primordial_core":3}),
    "phoenix_sovereign":(175,444000,{"primordial_core":4}),
    "infinity_wyrmling":(200,744000,{"primordial_core":5}),
}
SKILLS = (
    ("power_strike","💥","Power Strike",1,20,1.65),
    ("vampiric_slash","🩸","Vampiric Slash",8,30,1.25),
    ("arcane_burst","✨","Arcane Burst",20,40,2.0),
    ("void_crush","🌌","Void Crush",40,55,2.5),
)

RPG_STORE_FOOD = (
    ("🍎","Forest Apple","A crisp apple that restores hunger.",250,20),
    ("🍞","Woods Bread","Simple bread for long hunts.",400,30),
    ("🥩","Cooked Meat","Hearty meat prepared at the WoodsClub camp.",750,45),
    ("🍗","Hunter's Feast","A large meal for serious adventurers.",1500,70),
    ("🍯","Golden Feast","A luxurious meal that completely restores hunger.",3000,100),
    ("🥤","Energy Berry Drink","Sweet forest berries packed into a drink.",1200,35),
)

RPG_FOOD_ENERGY = {
    "Forest Apple": 5, "Woods Bread": 10, "Cooked Meat": 15,
    "Hunter's Feast": 25, "Golden Feast": 30, "Energy Berry Drink": 35,
}

RPG_ENERGY_POTIONS = (
    ("🧪","Small Energy Potion","Restores 10 RPG energy.",500,10),
    ("🔵","Energy Potion","Restores 25 RPG energy.",1000,25),
    ("💠","Greater Energy Potion","Restores 50 RPG energy.",1800,50),
    ("🌟","Ultimate Energy Potion","Restores 100 RPG energy.",3200,100),
)

RPG_RECOVERY_ITEMS = {
    "small_energy_potion": ("🧪","Small Energy Potion","Restores 10 RPG energy.",500,10,"potion"),
    "energy_potion": ("🔵","Energy Potion","Restores 25 RPG energy.",1000,25,"potion"),
    "greater_energy_potion": ("💠","Greater Energy Potion","Restores 50 RPG energy.",1800,50,"potion"),
    "ultimate_energy_potion": ("🌟","Ultimate Energy Potion","Restores 100 RPG energy.",3200,100,"potion"),
    "forest_apple": ("🍎","Forest Apple","Restores hunger and 5 RPG energy.",250,5,"food"),
    "woods_bread": ("🍞","Woods Bread","Restores hunger and 10 RPG energy.",400,10,"food"),
    "cooked_meat": ("🥩","Cooked Meat","Restores hunger and 15 RPG energy.",750,15,"food"),
    "hunters_feast": ("🍗","Hunter's Feast","Restores hunger and 25 RPG energy.",1500,25,"food"),
    "golden_feast": ("🍯","Golden Feast","Restores hunger and 30 RPG energy.",3000,30,"food"),
    "energy_berry_drink": ("🥤","Energy Berry Drink","Restores hunger and 35 RPG energy.",1200,35,"food"),
}

RPG_STORE_PRICES = {
    "Rust Sword":800,"Iron Blade":2500,"Flame Katana":7500,"Shadow Blade":14000,
    "Frost Reaver":30000,"Dragon Slayer":75000,"Void Edge":180000,
    "Leather Armor":600,"Iron Armor":2400,"Flame Armor":8000,"Shadow Armor":16000,
    "Frost Armor":32000,"Dragon Armor":85000,"Swift Charm":4500,
    "Warrior Amulet":16000,"Phoenix Ring":50000,"Void Pendant":110000,
    "Wolf Companion":7000,"Ember Fox":22000,"Guardian Turtle":45000,
    "Phoenix":90000,"Lucky Owl":140000,"Void Dragonling":300000,
    "Astral Edge":900000,
    "Abyssal Greatsword":1400000,
    "Worldsplitter":2200000,
    "Godfall Blade":3500000,
    "Infinity Reaver":6000000,
    "Astral Plate":850000,
    "Abyssal Carapace":1300000,
    "Worldroot Armor":2100000,
    "Godforged Aegis":3400000,
    "Infinity Regalia":5800000,
    "Sovereign Celestial Armor":50000000,
    "Eternity Overlord Armor":150000000,
    "Transcendent God Armor":500000000,
    "Starheart Pendant":800000,
    "Eclipse Crown":1250000,
    "Worldsoul Ring":2000000,
    "Fateweaver Charm":3300000,
    "Infinity Sigil":5600000,
    "Astral Fox":950000,
    "Abyssal Drake":1500000,
    "Worldturtle":2300000,
    "Phoenix Sovereign":3700000,
    "Infinity Wyrmling":6200000,
}

def _rpg_store_metadata(key):
    x=EQUIPMENT[key]
    return {
        "rpg_key":key,"slot":x[2],"required_level":0 if key in ("sovereign_armor","eternity_armor","transcendent_armor") else x[3],"attack":x[4],
        "defense":x[5],"speed":x[6],"ability":x[7],"description":_equipment_description(key),
        "rarity":("Prestige" if key in ("sovereign_armor","eternity_armor","transcendent_armor") else "Common" if x[3]<=5 else "Uncommon" if x[3]<=15 else "Rare" if x[3]<=30 else "Epic" if x[3]<=40 else "Legendary" if x[3]<=100 else "Mythic" if x[3]<=150 else "Divine"),

    }

def ensure_rpg_store():
    """Create/update only the WoodsClub-owned RPG catalogue entries."""
    with SessionLocal() as db:
        for key,x in EQUIPMENT.items():
            row=db.query(ShopItem).filter_by(name=x[1]).first()
            if not row:
                row=ShopItem(name=x[1],description=_equipment_description(key),price=RPG_STORE_PRICES.get(x[1],1000),stock=-1,category=x[2],metadata_json=_rpg_store_metadata(key))
                db.add(row)
            else:
                meta=dict(row.metadata_json or {});meta.update(_rpg_store_metadata(key))
                row.metadata_json=meta;row.category=x[2]
                row.price=RPG_STORE_PRICES.get(x[1],row.price)
                # Refresh descriptions for every existing RPG weapon and armor too.
                if x[2] in ("weapon","armor"):
                    row.description=_equipment_description(key)
        for emoji,name,description,price,restore in RPG_STORE_FOOD:
            row=db.query(ShopItem).filter_by(name=name).first()
            if not row:
                energy_restore=RPG_FOOD_ENERGY.get(name,0)
                row=ShopItem(name=name,description=f"{description} Restores +{energy_restore} RPG energy.",price=price,stock=-1,category="food",food_restore=restore,metadata_json={"rpg_food":True,"emoji":emoji,"rpg_energy_restore":energy_restore})
                db.add(row)
            else:
                energy_restore=RPG_FOOD_ENERGY.get(name,0)
                row.price=price;row.category="food";row.food_restore=restore
                row.description=f"{description} Restores +{energy_restore} RPG energy."
                meta=dict(row.metadata_json or {});meta.update({"rpg_food":True,"emoji":emoji,"rpg_energy_restore":energy_restore});row.metadata_json=meta
        for emoji,name,description,price,restore in RPG_ENERGY_POTIONS:
            row=db.query(ShopItem).filter_by(name=name).first()
            if not row:
                row=ShopItem(name=name,description=description,price=price,stock=-1,category="potion",metadata_json={"rpg_consumable":True,"rpg_energy_restore":restore,"emoji":emoji})
                db.add(row)
            else:
                row.description=description;row.price=price;row.category="potion"
                meta=dict(row.metadata_json or {});meta.update({"rpg_consumable":True,"rpg_energy_restore":restore,"emoji":emoji});row.metadata_json=meta
        db.commit()

def migrate_legacy_rpg_equipment():
    """Grandfather old RPG gear into the unified inventory without deleting ownership."""
    with SessionLocal() as db:
        catalog={}
        for item in db.query(ShopItem).all():
            key=(item.metadata_json or {}).get("rpg_key")
            if key:catalog[key]=item
        rows=db.query(RPGInventory).filter(RPGInventory.item_type=="equipment").all()
        for row in rows:
            item=catalog.get(row.item_key)
            if not item:continue
            inv=db.query(InventoryItem).filter_by(user_id=row.user_id,item_id=item.id).first()
            if inv:inv.quantity+=row.quantity
            else:db.add(InventoryItem(user_id=row.user_id,item_id=item.id,quantity=row.quantity))
            db.delete(row)
        db.commit()

def now(): return datetime.now(timezone.utc)

def utc_aware(value):
    """Normalize SQLite-naive and timezone-aware datetimes to UTC-aware."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

def xp_needed(level):
    """XP needed for the next level: 1,500 × the player's current level."""
    level=max(1,min(MAX_LEVEL,int(level)))
    return level * 1_500

def profile(db, uid):
    p=db.get(RPGProfile,uid)
    if not p:
        p=RPGProfile(user_id=uid,level=1,xp=0,energy=100)
        db.add(p);db.flush()
    return p

def stats(db,p):
    level=max(1,min(MAX_LEVEL,int(p.level)))
    post_100_levels=max(0,level-100)

    # Keep the original progression through level 100. From level 101 onward,
    # grant +200 HP per level so players can survive high-tier bosses and mobs.
    # This replaces the old +25 post-100 HP bonus; levels 1-100 are unchanged.
    hp=500+level*80+(post_100_levels*200)
    post_150_levels=max(0,level-150)
    atk=60+level*12+(post_100_levels*5)+(post_150_levels*30)
    defense=35+level*8
    speed=50+level*3

    load=db.get(RPGLoadout,p.user_id)
    equipped=((load.weapon if load else None),(load.armor if load else None),(load.accessory if load else None),(load.pet if load else None))
    for key in equipped:
        item=EQUIPMENT.get(key or "")
        if item:
            atk+=item[4]
            item_defense=item[5]
            # Equipped endgame armor gains a modest defense bonus at every
            # level above 100; non-armor equipment keeps its listed defense.
            if item[2]=="armor" and post_100_levels:
                item_defense=int(item_defense*(1+post_100_levels*0.0075))
            defense+=item_defense
            speed+=item[6]
    passive={
        "rust_sword":("atk",1.08),"iron_blade":("atk",1.10),"flame_katana":("atk",1.12),
        "shadow_blade":("speed",1.08),"frost_reaver":("def",1.12),"dragon_slayer":("atk",1.15),
        "void_edge":("atk",1.18),"leather_armor":("speed",1.05),"iron_armor":("def",1.10),
        "flame_armor":("hp",1.08),"shadow_armor":("speed",1.10),"frost_armor":("def",1.15),
        "dragon_armor":("hp",1.12),"swift_charm":("speed",1.12),"warrior_amulet":("atk",1.08),
        "phoenix_ring":("hp",1.10),"void_pendant":("atk",1.10),"wolf_companion":("atk",1.08),
        "ember_fox_pet":("atk",1.10),"guardian_turtle":("def",1.12),"phoenix_pet":("hp",1.10),
        "lucky_owl":("speed",1.12),"void_dragonling":("atk",1.15),
        "astral_edge":("atk",1.18),
        "abyssal_greatsword":("atk",1.20),
        "worldsplitter":("atk",1.22),
        "godfall_blade":("atk",1.25),
        "infinity_reaver":("atk",1.28),
        "astral_plate":("def",1.18),
        "abyssal_carapace":("def",1.20),
        "worldroot_armor":("hp",1.22),
        "godforged_aegis":("def",1.25),
        "infinity_regalia":("hp",1.28),
        "starheart_pendant":("atk",1.15),
        "eclipse_crown":("speed",1.15),
        "worldsoul_ring":("hp",1.18),
        "fateweaver_charm":("atk",1.20),
        "infinity_sigil":("def",1.22),
        "astral_fox":("speed",1.15),
        "abyssal_drake":("atk",1.18),
        "worldturtle":("def",1.20),
        "phoenix_sovereign":("hp",1.20),
        "infinity_wyrmling":("atk",1.25),
    }
    for key in equipped:
        effect=passive.get(key)
        if effect:
            stat,mult=effect
            if stat=="atk":atk=int(atk*mult)
            elif stat=="def":defense=int(defense*mult)
            elif stat=="speed":speed=int(speed*mult)
            elif stat=="hp":
                if key in ("flame_armor","dragon_armor","worldroot_armor","infinity_regalia") and post_100_levels:
                    mult += post_100_levels*0.002
                hp=int(hp*mult)
    prestige_bonuses={"sovereign_armor":(1.60,1.35),"eternity_armor":(1.90,1.50),"transcendent_armor":(2.30,1.75)}
    for key in equipped:
        bonus=prestige_bonuses.get(key)
        if bonus:
            hp=int(hp*bonus[0]);atk=int(atk*bonus[1])
    return hp,max(1,atk),max(1,defense),max(1,speed)

def level_up(p):
    levels=[]
    while p.level<MAX_LEVEL and p.xp>=xp_needed(p.level):
        p.xp-=xp_needed(p.level);p.level+=1;levels.append(p.level)
    return levels

def add_item(db,uid,key,qty=1,kind="material"):
    if qty<=0:return
    # Atomic upsert: inventory has a composite (user_id, item_key) primary key.
    # This also safely combines duplicate drops in the same hunt.
    dialect=db.bind.dialect.name
    if dialect=="postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect=="sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        row=db.query(RPGInventory).filter_by(user_id=uid,item_key=key).with_for_update().first()
        if row:
            row.quantity+=qty;row.item_type=kind
        else:
            db.add(RPGInventory(user_id=uid,item_key=key,quantity=qty,item_type=kind))
            db.flush()
        return
    stmt=insert(RPGInventory).values(user_id=uid,item_key=key,quantity=qty,item_type=kind)
    stmt=stmt.on_conflict_do_update(
        index_elements=[RPGInventory.user_id,RPGInventory.item_key],
        set_={"quantity":RPGInventory.quantity+stmt.excluded.quantity,"item_type":kind},
    )
    db.execute(stmt)

def hit(attack,defense,crit=0,mult=1):
    # High-tier player damage: scale from attack power multiplicatively so
    # endgame monster/boss defense cannot flatten upgraded equipment.
    attack=max(1,int(attack))
    defense=max(0,int(defense))
    critical=random.random()<crit
    mitigation=min(0.45, defense/(attack+defense+1)*0.45)
    base=attack*random.uniform(.92,1.08)*max(0.1,float(mult))*4.0
    damage=base*(1-mitigation)
    if critical:
        damage*=2.5
    return max(1,int(damage)),critical


def monster_hit(attack,defense,mult=1):
    """Monster damage with diminishing-returns defense; defense can never nullify a hit."""
    defense=max(0,int(defense))
    mitigation=min(0.80,defense/(defense+450))
    damage=attack*random.uniform(.92,1.08)*(1-mitigation)*mult
    # Even heavily geared players take at least 20% of the monster's base hit.
    return max(1,int(max(attack*0.20*mult,damage)))

async def db_run(fn): return await asyncio.to_thread(fn)

def read_stats(uid):
    with SessionLocal() as db:
        p=profile(db,uid);return stats(db,p)

def quest_update(db,uid,hunts=0,wins=0,kills=0,wc=0):
    day=now().date().isoformat()
    # Ensure the single per-user row exists without racing another RPG action.
    dialect=db.bind.dialect.name
    if dialect=="postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect=="sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        insert=None
    if insert is not None:
        stmt=insert(RPGQuestState).values(
            user_id=uid,day_key=day,hunts=0,wins=0,kills=0,wc_earned=0,rewarded=False
        ).on_conflict_do_nothing(index_elements=[RPGQuestState.user_id])
        db.execute(stmt)
    else:
        q=db.get(RPGQuestState,uid)
        if q is None:
            q=RPGQuestState(user_id=uid,day_key=day,hunts=0,wins=0,kills=0,wc_earned=0,rewarded=False)
            db.add(q);db.flush()
    q=db.query(RPGQuestState).filter_by(user_id=uid).with_for_update().one()
    # Reset the existing row in place for a new day; never INSERT a duplicate PK.
    if q.day_key!=day:
        q.day_key=day;q.hunts=0;q.wins=0;q.kills=0;q.wc_earned=0;q.rewarded=False
    q.hunts+=hunts;q.wins+=wins;q.kills+=kills;q.wc_earned+=wc
    complete=q.hunts>=3 and q.wins>=1 and q.kills>=5 and q.wc_earned>=2000
    reward=0
    if complete and not q.rewarded:
        q.rewarded=True;reward=5000
        a=db.get(EconomyAccount,uid)
        if not a:a=EconomyAccount(user_id=uid,balance=0,bank=0);db.add(a)
        a.balance+=reward
    return reward

def _monster_bracket(level):
    """Keep hunts close to the player's level across the full 1–200 range.

    A small two-level upward allowance keeps progression rewarding without
    exposing low-level players to endgame monsters. The five-level lower
    allowance avoids making hunts feel stuck when monster levels are sparse.
    """
    level=max(1,min(MAX_LEVEL,int(level)))
    return max(1,level-5),min(MAX_LEVEL,level+2)

def monster_for(level):
    low,high=_monster_bracket(level)
    eligible=[m for m in MONSTERS if low<=m[3]<=high]
    if not eligible:
        eligible=[min(MONSTERS,key=lambda m:abs(m[3]-min(high,max(low,level))))]
    return random.choice(eligible)

def strongest_monster_for(level):
    low,high=_monster_bracket(level)
    eligible=[m for m in MONSTERS if low<=m[3]<=high]
    return max(eligible or MONSTERS,key=lambda m:m[4])

def loot_text(items):
    return ", ".join(f"{LOOT[k][0]} {LOOT[k][1]} ×{q}" for k,q in items)

class HuntView(discord.ui.View):
    def __init__(self,uid,m,hp,energy,is_boss=False):
        super().__init__(timeout=600)
        self.uid=uid;self.m=m;self.hp=hp;self.max_hp=hp;self.mhp=m[4];self.energy=energy;self.done=False;self.is_boss=is_boss
        self.action_lock=asyncio.Lock();self.last_enemy_ability=""
        for label,style,emoji,fn in (
            ("Attack",discord.ButtonStyle.danger,"⚔️",self.attack),
            ("Skill",discord.ButtonStyle.primary,"✨",self.skill),
            ("Defend",discord.ButtonStyle.secondary,"🛡️",self.defend),
            ("Run",discord.ButtonStyle.secondary,"🏃",self.run),
        ):
            b=discord.ui.Button(label=label,style=style,emoji=emoji);b.callback=fn;self.add_item(b)
    async def interaction_check(self,i):
        if i.user.id!=self.uid:
            await i.response.send_message("This hunt belongs to another player.",ephemeral=True);return False
        return True
    def text(self,extra=""):
        ability=MONSTER_ABILITIES.get(self.m[0])
        ability_line=f"\n🧬 Ability: **{ability[0]}**" if ability else ""
        return f"{self.m[1]} **{self.m[2]}** • Lv {self.m[3]}{ability_line}\n❤️ You: **{max(0,self.hp)}/{self.max_hp}**\n👹 Enemy: **{max(0,self.mhp)}/{self.m[4]}**\n⚡ Energy: **{self.energy}/100**\n\n{extra}"
    async def enemy(self,guard=False):
        _,_,defense,_=await db_run(lambda:read_stats(self.uid))
        ability=MONSTER_ABILITIES.get(self.m[0])
        triggered=bool(ability and random.random()<ability[1])
        multiplier=ability[2] if triggered else 1.0
        if guard:multiplier*=.55
        damage=monster_hit(self.m[5],defense,mult=multiplier)
        note=""
        if triggered:
            name,_,_,effect,power=ability
            if effect in ("drain","shield"):
                healed=max(1,int(self.m[4]*power))
                self.mhp=min(self.m[4],self.mhp+healed)
                note=f" 🛡️ **{name}** restored {healed:,} enemy HP."
            elif effect in ("burn","poison"):
                extra=max(1,int(self.m[5]*power))
                damage+=extra
                note=f" ☣️ **{name}** added {extra:,} damage."
            else:
                note=f" ✨ **{name}** activated!"
        self.hp=max(0,self.hp-damage)
        self.last_enemy_ability=note
        return damage
    async def turn(self,i,mult=1,cost=0,label="⚔️ Attack"):
        # Acknowledge immediately; an expired Discord interaction must not run a turn.
        if not await _ack_hunt_interaction(i):
            return
        async with self.action_lock:
            if self.done:return await i.followup.send("This hunt is already finished.",ephemeral=True)
            if cost and self.energy<cost:return await i.followup.send("You need **20 energy**.",ephemeral=True)
            _,attack,_,speed=await db_run(lambda:read_stats(self.uid))
            self.energy-=cost;damage,crit=hit(attack,self.m[6],min(.35,.05+speed/5000),mult);self.mhp=max(0,self.mhp-damage)
            if self.mhp<=0:return await self.win(i,damage,crit,label)
            enemy=await self.enemy()
            if self.hp<=0:return await self.lose(i,"💀 Your HP reached 0. The monster defeated you.")
            await i.edit_original_response(content=self.text(f"{label} dealt **{damage}**{' 💥 CRITICAL' if crit else ''}.\n👹 Enemy dealt **{enemy}**.{getattr(self, 'last_enemy_ability', '')}"),view=self)
    async def attack(self,i):await self.turn(i)
    async def skill(self,i):
        await self.turn(i,1.65,20,"✨ Power Strike")
    async def defend(self,i):
        if not await _ack_hunt_interaction(i):
            return
        async with self.action_lock:
            if self.done:return await i.followup.send("This hunt is already finished.",ephemeral=True)
            damage=await self.enemy(True)
            if self.hp<=0:return await self.lose(i,"💀 Your HP reached 0. The monster defeated you.")
            await i.edit_original_response(content=self.text(f"🛡️ You guarded. Enemy dealt only **{damage}**.{getattr(self, 'last_enemy_ability', '')}"),view=self)
    async def run(self,i):
        if not await _ack_hunt_interaction(i):
            return
        async with self.action_lock:
            if self.done:return await i.followup.send("This hunt is already finished.",ephemeral=True)
            self.done=True
            for c in self.children:c.disabled=True
            await i.edit_original_response(content="🏃 You escaped. No rewards were granted.",view=self)
    async def win(self,i,damage,crit,label):
        # Commit all rewards before marking the view complete.
        def save():
            with SessionLocal() as db:
                p=profile(db,self.uid);a=db.get(EconomyAccount,self.uid)
                if not a:a=EconomyAccount(user_id=self.uid,balance=0,bank=0);db.add(a)
                a.balance+=self.m[8];p.xp+=self.m[7]
                if not self.is_boss:p.hunts+=1;p.kills+=1
                p.hunt_earnings+=self.m[8];p.energy=min(100,p.energy+10)
                drops=[]
                for key,lo,hi in self.m[9]:
                    q=random.randint(lo,hi);add_item(db,self.uid,key,q);drops.append((key,q))
                if self.m[9] and random.random()<.10:
                    bonus_key=random.choice(self.m[9])[0]
                    add_item(db,self.uid,bonus_key,1,"material");drops.append((bonus_key,1))
                levels=level_up(p);reward=0 if self.is_boss else quest_update(db,self.uid,1,0,1,self.m[8]);p.last_hunt=now()
                spawn_boss=(not self.is_boss and p.kills>0 and p.kills%10==0)
                db.commit()
                return levels,drops,reward,spawn_boss
        try:
            levels,drops,qreward,spawn_boss=await db_run(save)
        except Exception as exc:
            logger.exception(
                "RPG hunt reward save failed | user_id=%s monster=%s error=%s",
                self.uid, self.m[0], exc,
            )
            await i.edit_original_response(
                content=self.text(
                    "⚠️ Victory reached, but rewards could not be confirmed as saved. "
                    "Please don't retry repeatedly; an administrator should check the bot log."
                ),
                view=self,
            )
            return
        self.done=True
        for c in self.children:c.disabled=True
        msg=f"{label} dealt **{damage}**{' 💥 CRITICAL' if crit else ''}.\n\n🏆 **Victory!**\n💰 +**{self.m[8]:,} WC** • ✨ +**{self.m[7]} XP**\n🎁 {loot_text(drops)}"
        if levels:msg+=f"\n🎉 **Level up → {levels[-1]}**"
        if qreward:msg+=f"\n🎯 **Daily quests complete! +{qreward:,} WC**"
        if spawn_boss:
            # A personal boss scales from the strongest monster in the player's
            # current hunt bracket, with substantially higher HP and damage.
            base=strongest_monster_for(self.m[3])
            boss_mon=(f"hunt_boss_{self.uid}","👑",f"10-Kill Apex Boss: {base[2]}",base[3],
                max(5000,base[4]*3),max(120,base[5]*2),max(50,base[6]*2),
                max(500,base[7]*3),max(1000,base[8]*3),base[9])
            boss_view=HuntView(self.uid,boss_mon,self.max_hp,self.energy,is_boss=True)
            msg+="\n\n👑 **10 MONSTER STREAK! A powerful boss has appeared!**"
            await i.edit_original_response(content=self.text(msg)+"\n\n"+boss_view.text("Defeat this boss for bonus WC, XP and loot!"),view=boss_view)
            return
        await i.edit_original_response(content=self.text(msg),view=self)
    async def lose(self,i,reason):
        self.done=True
        for c in self.children:c.disabled=True
        await i.edit_original_response(content=self.text(reason+"\nNo rewards were granted."),view=self)

async def hunt(i):
    await i.response.defer()
    t=now()
    def start():
        with SessionLocal() as db:
            p=profile(db,i.user.id);last=p.last_hunt
            if last:
                if last.tzinfo is None:last=last.replace(tzinfo=timezone.utc)
                remaining=HUNT_COOLDOWN-(t-last).total_seconds()
                if remaining>0:return None,f"⏳ Hunt cooldown: **{int(remaining)+1}s**."
            if p.energy<5:return None,"⚡ You need **5 energy** to hunt. Buy recovery items from **/shop**, use them with **/rpg use**, or recover **20 energy** with **/rpg rest**."
            p.last_hunt=t;p.energy-=5;m=monster_for(p.level);hp=stats(db,p)[0];db.commit();return (m,hp,p.energy),None
    data,error=await db_run(start)
    if error:return await i.followup.send(error,ephemeral=True)
    m,hp,energy=data;v=HuntView(i.user.id,m,hp,energy)
    await i.followup.send(f"🏹 **WoodsClub Hunt**\nYou encountered {m[1]} **{m[2]}**!\n\n{v.text('Choose your action.')}",view=v)

def battle_active(db,uid):
    row=db.query(RPGBattle).filter(RPGBattle.status=="active",((RPGBattle.challenger_id==uid)|(RPGBattle.opponent_id==uid))).first()
    if row and row.expires_at and utc_aware(row.expires_at) <= now():
        row.status="abandoned";db.commit();return None
    return row

def battle_state(bid):
    with SessionLocal() as db:
        b=db.get(RPGBattle,bid)
        if not b:return None
        return b.challenger_id,b.opponent_id,b.challenger_hp,b.opponent_hp,b.challenger_energy,b.opponent_energy,b.turn_user_id,b.bet

def battle_text(s,extra=""):
    if not s:return "This battle is no longer active."
    return f"⚔️ **WoodsClub RPG Battle**\n<@{s[0]}> ❤️ **{s[2]}** • ⚡ {s[4]}\n<@{s[1]}> ❤️ **{s[3]}** • ⚡ {s[5]}\n\n{extra}\n\nTurn: <@{s[6]}>"

class PvPView(discord.ui.View):
    def __init__(self,bid):
        super().__init__(timeout=600);self.bid=bid
        for label,style,emoji,fn in (
            ("Attack",discord.ButtonStyle.danger,"⚔️",self.attack),
            ("Skill",discord.ButtonStyle.primary,"✨",self.skill),
            ("Defend",discord.ButtonStyle.secondary,"🛡️",self.defend),
            ("Surrender",discord.ButtonStyle.danger,"🏳️",self.surrender),
        ):
            b=discord.ui.Button(label=label,style=style,emoji=emoji);b.callback=fn;self.add_item(b)
    async def act(self,i,kind):
        await i.response.defer()
        def run():
            with SessionLocal() as db:
                b=db.query(RPGBattle).filter_by(id=self.bid).with_for_update().first()
                if not b or b.status!="active":return {"error":"This battle is no longer active."}
                if i.user.id!=b.turn_user_id:return {"error":"It is not your turn."}
                actor=i.user.id;target=b.opponent_id if actor==b.challenger_id else b.challenger_id
                ap=profile(db,actor);tp=profile(db,target);_,atk,adef,spd=stats(db,ap);_,_,tdef,_=stats(db,tp)
                energy=b.challenger_energy if actor==b.challenger_id else b.opponent_energy
                if kind=="surrender":
                    winner=target;damage=0;action="🏳️ Surrender"
                elif kind=="defend":
                    winner=None;damage=0;action="🛡️ Defend"
                else:
                    if kind=="skill":
                        if energy<20:return {"error":"You need **20 energy**."}
                        energy-=20;mult=1.65;action="✨ Power Strike"
                    else:mult=1;action="⚔️ Attack"
                    damage,crit=hit(atk,tdef,min(.35,.05+spd/5000),mult);winner=None;action+=(" 💥 CRITICAL" if crit else "")
                if actor==b.challenger_id:
                    b.challenger_energy=min(100,energy+5);b.opponent_hp=max(0,b.opponent_hp-damage)
                else:
                    b.opponent_energy=min(100,energy+5);b.challenger_hp=max(0,b.challenger_hp-damage)
                if kind=="surrender" or b.challenger_hp<=0 or b.opponent_hp<=0:
                    if kind!="surrender":winner=actor
                    b.status="completed";b.winner_id=winner
                    wp=profile(db,winner);loser=target if winner==actor else actor;lp=profile(db,loser)
                    wp.wins+=1;wp.win_streak+=1;wp.best_win_streak=max(wp.best_win_streak,wp.win_streak);lp.losses+=1;lp.win_streak=0
                    reward=500
                    if b.bet:
                        aa=db.get(EconomyAccount,b.challenger_id);bb=db.get(EconomyAccount,b.opponent_id)
                        if not aa or aa.balance<b.bet or not bb or bb.balance<b.bet:return {"error":"The battle bet can no longer be covered; no payout was made."}
                        aa.balance-=b.bet;bb.balance-=b.bet;reward=b.bet*2
                    a=db.get(EconomyAccount,winner)
                    if not a:a=EconomyAccount(user_id=winner,balance=0,bank=0);db.add(a)
                    a.balance+=reward
                    quest_reward=quest_update(db,winner,0,1,0,reward)
                    db.commit()
                    return {"end":True,"text":f"{action}."+"\n🏆 **<@"+str(winner)+"> wins!**\n💰 Reward: **"+f"{reward:,} WC**"+(f"\n🎯 Daily quests complete! +{quest_reward:,} WC" if quest_reward else "")}
                b.turn_user_id=target;db.commit()
                return {"text":f"{action} dealt **{damage}**.\nNow it is <@{target}>'s turn."}
        result=await db_run(run)
        if result.get("error"):return await i.followup.send(result["error"],ephemeral=True)
        if result.get("end"):
            for c in self.children:c.disabled=True
            return await i.edit_original_response(content=result["text"],view=self)
        state=await db_run(lambda:battle_state(self.bid))
        await i.edit_original_response(content=battle_text(state,result["text"]),view=self)
    async def attack(self,i):await self.act(i,"attack")
    async def skill(self,i):await self.act(i,"skill")
    async def defend(self,i):await self.act(i,"defend")
    async def surrender(self,i):await self.act(i,"surrender")

class BattleInvite(discord.ui.View):
    def __init__(self,bid,opponent):
        super().__init__(timeout=180);self.bid=bid;self.opponent=opponent
        a=discord.ui.Button(label="Accept",style=discord.ButtonStyle.success,emoji="⚔️");a.callback=self.accept;self.add_item(a)
        d=discord.ui.Button(label="Decline",style=discord.ButtonStyle.danger,emoji="✖");d.callback=self.decline;self.add_item(d)
    async def accept(self,i):
        if i.user.id!=self.opponent:return await i.response.send_message("Only the invited player can accept.",ephemeral=True)
        await i.response.defer()
        def start():
            with SessionLocal() as db:
                b=db.query(RPGBattle).filter_by(id=self.bid).with_for_update().first()
                if not b or b.status!="pending":return None,"This challenge is no longer pending."
                if utc_aware(b.expires_at)<=now():b.status="expired";db.commit();return None,"This challenge expired."
                if battle_active(db,b.challenger_id) or battle_active(db,b.opponent_id):return None,"One player is already in an RPG battle."
                cp=profile(db,b.challenger_id);op=profile(db,b.opponent_id);b.status="active";b.expires_at=now()+timedelta(minutes=30);b.turn_user_id=b.challenger_id;b.challenger_hp=stats(db,cp)[0];b.opponent_hp=stats(db,op)[0];b.challenger_energy=100;b.opponent_energy=100;db.commit();return b.id,None
        bid,error=await db_run(start)
        if error:return await i.followup.send(error,ephemeral=True)
        await i.edit_original_response(content=battle_text(await db_run(lambda:battle_state(bid)),"🔥 Battle started!"),view=PvPView(bid))
    async def decline(self,i):
        if i.user.id!=self.opponent:return await i.response.send_message("Only the invited player can decline.",ephemeral=True)
        await i.response.defer()
        def close():
            with SessionLocal() as db:
                b=db.get(RPGBattle,self.bid)
                if not b or b.status!="pending":return False
                b.status="declined";db.commit();return True
        await db_run(close);await i.edit_original_response(content="🏳️ RPG battle declined.",view=None)

async def challenge(i,opponent,bet):
    if opponent.id==i.user.id:return await i.response.send_message("You cannot battle yourself.",ephemeral=True)
    if bet<0 or bet>1_000_000:return await i.response.send_message("Bet must be between 0 and 1,000,000 WC.",ephemeral=True)
    await i.response.defer()
    def create():
        with SessionLocal() as db:
            if battle_active(db,i.user.id) or battle_active(db,opponent.id):return None,"One player is already in an RPG battle."
            if bet:
                a=db.get(EconomyAccount,i.user.id);b=db.get(EconomyAccount,opponent.id)
                if not a or a.balance<bet:return None,"You do not have enough wallet WC for that bet."
                if not b or b.balance<bet:return None,"The opponent does not have enough wallet WC for that bet."
            row=RPGBattle(guild_id=i.guild.id if i.guild else None,challenger_id=i.user.id,opponent_id=opponent.id,bet=bet,status="pending",expires_at=now()+timedelta(minutes=3));db.add(row);db.commit();return row.id,None
    bid,error=await db_run(create)
    if error:return await i.followup.send(error,ephemeral=True)
    await i.followup.send(f"⚔️ **RPG Battle Challenge**\n<@{i.user.id}> challenged <@{opponent.id}>.\nBet: **{bet:,} WC each**\nExpires in 3 minutes.",view=BattleInvite(bid,opponent.id))

async def rpg_rest(i):
    await i.response.defer(ephemeral=True)
    def recover():
        with SessionLocal() as db:
            p=profile(db,i.user.id);t=now()
            if p.energy>=100:return {"error":"⚡ Your energy is already full (**100/100**)."}
            last=p.last_rest
            if last:
                if last.tzinfo is None:last=last.replace(tzinfo=timezone.utc)
                remaining=timedelta(minutes=30)-(t-last)
                if remaining.total_seconds()>0:
                    return {"error":f"🔥 You can rest again <t:{int((last+timedelta(minutes=30)).timestamp())}:R>."}
            before=p.energy;p.energy=min(100,p.energy+20);max_hp=stats(db,p)[0];hp_before=p.boss_hp if p.boss_hp is not None else max_hp;p.boss_hp=max_hp;p.last_rest=t;db.commit()
            return {"before":before,"after":p.energy,"hp_before":hp_before,"hp_after":p.boss_hp,"max_hp":max_hp}
    result=await db_run(recover)
    if "error" in result:return await i.followup.send(result["error"],ephemeral=True)
    await i.followup.send(f"🔥 You rested at the WoodsClub campfire. Energy: **{result['before']}/100 → {result['after']}/100** (+20).\n❤️ HP: **{result['hp_before']:,}/{result['max_hp']:,} → {result['hp_after']:,}/{result['max_hp']:,}**.",ephemeral=True)

async def rpg_use(i,item_key):
    item_data=RPG_RECOVERY_ITEMS.get(item_key)
    if not item_data:return await i.response.send_message("Unknown recovery item.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    emoji,name,_,_,restore,category=item_data
    def consume():
        with SessionLocal() as db:
            p=profile(db,i.user.id)
            shop_item=db.query(ShopItem).filter_by(name=name).with_for_update().first()
            if not shop_item:return {"error":"That recovery item is not available in the shop yet. Please try again shortly."}
            meta=dict(shop_item.metadata_json or {})
            actual_restore=max(0,int(meta.get("rpg_energy_restore",0) or 0))
            if actual_restore<=0 or (category=="potion" and not meta.get("rpg_consumable")):
                return {"error":"That item is not configured as an RPG energy recovery item."}
            inv=db.query(InventoryItem).filter_by(user_id=i.user.id,item_id=shop_item.id).with_for_update().first()
            if not inv or inv.quantity<1:return {"error":f"You do not own **{name}**. Buy it from **/shop** first."}
            if p.energy>=100:return {"error":"⚡ Your energy is already full (**100/100**). Your item was not consumed."}
            before=p.energy;p.energy=min(100,p.energy+actual_restore);gained=p.energy-before
            inv.quantity-=1
            if inv.quantity<=0:db.delete(inv)
            db.commit()
            return {"before":before,"after":p.energy,"gained":gained,"name":name,"emoji":emoji}
    result=await db_run(consume)
    if "error" in result:return await i.followup.send(result["error"],ephemeral=True)
    await i.followup.send(f"{result['emoji']} Used **{result['name']}**. Energy: **{result['before']}/100 → {result['after']}/100** (+{result['gained']}).",ephemeral=True)

async def rpg_profile(i):
    await i.response.defer()
    def read():
        with SessionLocal() as db:
            p=profile(db,i.user.id);hp,atk,defense,speed=stats(db,p);load=db.get(RPGLoadout,i.user.id);count=sum(x.quantity for x in db.query(RPGInventory).filter_by(user_id=i.user.id).all());return p,hp,atk,defense,speed,load,count
    p,hp,atk,defense,speed,load,count=await db_run(read)
    e=discord.Embed(title=f"⚔️ {i.user.display_name}'s WoodsClub RPG",color=0x8B5CF6)
    e.add_field(name="Level",value=f"**{p.level}**\nXP {p.xp}/{xp_needed(p.level)}",inline=True)
    e.add_field(name="Energy",value=f"⚡ **{p.energy}/100**",inline=True)
    e.add_field(name="Stats",value=f"❤️ {hp}\n⚔️ {atk}\n🛡️ {defense}\n⚡ {speed}",inline=True)
    e.add_field(name="Record",value=f"🏹 {p.hunts} hunts\n☠️ {p.kills} kills\n🏆 {p.wins} wins\n💀 {p.losses} losses\n🔥 {p.best_win_streak} streak",inline=True)
    e.add_field(name="Equipment",value=f"⚔️ {EQUIPMENT.get(load.weapon,('','','',0,0,0,0))[1] if load and load.weapon else 'None'}\n🛡️ {EQUIPMENT.get(load.armor,('','','',0,0,0,0))[1] if load and load.armor else 'None'}\n💍 {EQUIPMENT.get(load.accessory,('','','',0,0,0,0))[1] if load and load.accessory else 'None'}\n🐾 {EQUIPMENT.get(load.pet,('','','',0,0,0,0))[1] if load and load.pet else 'None'}",inline=False)
    e.set_footer(text="WoodsClub RPG • Uses your existing global WC")
    await i.followup.send(embed=e)

async def rpg_inventory(i):
    await i.response.defer(ephemeral=True)
    rows=await db_run(lambda:_inventory_rows(i.user.id))
    if not rows:return await i.followup.send("🎒 Your RPG inventory is empty.",ephemeral=True)
    lines=[]
    for key,q,kind in rows:
        x=LOOT.get(key)
        if x:lines.append(f"{x[0]} **{x[1]}** ×{q} • {kind}")
        elif key in EQUIPMENT:lines.append(f"{EQUIPMENT[key][0]} **{EQUIPMENT[key][1]}** ×{q} • equipment")
    await i.followup.send("🎒 **RPG Inventory**\n"+"\n".join(lines[:50]),ephemeral=True)
def _inventory_rows(uid):
    with SessionLocal() as db:return [(x.item_key,x.quantity,x.item_type) for x in db.query(RPGInventory).filter_by(user_id=uid).order_by(RPGInventory.item_type,RPGInventory.item_key).all()]

async def equipment_autocomplete(interaction,current):
    current=(current or "").lower()
    return [app_commands.Choice(name=(f"{v[1]} • No level requirement" if v[3]==0 else f"{v[1]} • Lv {v[3]}")[:100],value=k)
            for k,v in EQUIPMENT.items() if current in k.lower() or current in v[1].lower()][:25]

async def loot_autocomplete(interaction,current):
    current=(current or "").lower()
    return [app_commands.Choice(name=v[1][:100],value=k)
            for k,v in LOOT.items() if current in k.lower() or current in v[1].lower()][:25]

def choices(data):
    return [app_commands.Choice(name=v[1][:100],value=k) for k,v in data.items()]

async def rpg_equipment(i):
    await i.response.defer(ephemeral=True)
    groups={"weapon":[],"armor":[],"accessory":[],"pet":[]}
    for key,v in EQUIPMENT.items():
        price=RPG_STORE_PRICES.get(v[1],0)
        requirement="No level requirement" if v[3]==0 else f"Lv {v[3]} required"
        detail=_equipment_description(key) if v[2] in ("weapon","armor") else f"+{v[4]} ATK • +{v[5]} DEF • +{v[6]} SPD • {v[7]}"
        groups.setdefault(v[2],[]).append(f"{v[0]} **{v[1]}** • {requirement} • {price:,} WC\n{detail} • 🛒 /shop")
    e=discord.Embed(title="⚔️ WoodsClub RPG Equipment & Pets",description="Every weapon, armor, accessory and pet must be purchased from the global store before it can be equipped.",color=0xE8C98F)
    for slot,title in (("weapon","⚔️ Weapons"),("armor","🛡️ Armor"),("accessory","💍 Accessories"),("pet","🐾 Pets")):
        items=groups.get(slot,[])
        page_size=3 if slot in ("weapon","armor") else 5
        for offset in range(0,len(items),page_size):
            suffix=f" • {offset//page_size+1}" if len(items)>page_size else ""
            e.add_field(name=title+suffix,value="\n\n".join(items[offset:offset+page_size]),inline=False)
    e.set_footer(text="WoodsClub RPG • Buy first with /shop, then use /rpg equip")
    await i.followup.send(embed=e,ephemeral=True)

async def equip(i,key):
    x=EQUIPMENT.get(key)
    if not x:return await i.response.send_message("Unknown equipment.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    def save():
        with SessionLocal() as db:
            p=profile(db,i.user.id)
            if x[3]>0 and p.level<x[3]:return f"🔒 Requires RPG level **{x[3]}**."
            shop_item=None
            for candidate in db.query(ShopItem).all():
                if (candidate.metadata_json or {}).get("rpg_key")==key:
                    shop_item=candidate
                    break
            if not shop_item:return "❌ That equipment is not available in the global store."
            inv=db.query(InventoryItem).filter_by(user_id=i.user.id,item_id=shop_item.id).with_for_update().first()
            if not inv or inv.quantity<1:return "🛒 You must purchase **"+x[1]+"** from **/shop** before you can equip it."
            load=db.get(RPGLoadout,i.user.id)
            if not load:load=RPGLoadout(user_id=i.user.id);db.add(load)
            setattr(load,x[2],key);db.commit();return f"✅ Equipped **{x[0]} {x[1]}**. Passive: {x[7]}"
    await i.followup.send(await db_run(save),ephemeral=True)

async def forge(i,key):
    recipe=RECIPES.get(key)
    if not recipe:return await i.response.send_message("That item cannot be forged.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    def craft():
        with SessionLocal() as db:
            p=profile(db,i.user.id)
            if p.level<recipe[0]:return f"🔒 Requires RPG level **{recipe[0]}**."
            a=db.get(EconomyAccount,i.user.id)
            if not a or a.balance<recipe[1]:return f"💰 You need **{recipe[1]:,} WC**."
            rows={x.item_key:x for x in db.query(RPGInventory).filter_by(user_id=i.user.id).with_for_update().all()}
            for k,q in recipe[2].items():
                if not rows.get(k) or rows[k].quantity<q:return f"❌ You need **{q}× {LOOT[k][1]}**."
            for k,q in recipe[2].items():
                rows[k].quantity-=q
                if rows[k].quantity<=0:db.delete(rows[k])
            a.balance-=recipe[1]
            voucher=f"forge_discount:{key}"
            add_item(db,i.user.id,voucher,1,"forge_discount")
            db.commit()
            return f"🔨 Forged a **25% store discount voucher** for **{EQUIPMENT[key][0]} {EQUIPMENT[key][1]}**. Buy it from **/shop** to use it."
    await i.followup.send(await db_run(craft),ephemeral=True)

async def sell(i,key,qty):
    x=LOOT.get(key)
    if not x:return await i.response.send_message("Only RPG loot can be sold.",ephemeral=True)
    if qty<1 or qty>1000:return await i.response.send_message("Quantity must be 1–1000.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    def do():
        with SessionLocal() as db:
            row=db.query(RPGInventory).filter_by(user_id=i.user.id,item_key=key).with_for_update().first()
            if not row or row.quantity<qty:return "❌ You do not have enough of that loot."
            a=db.get(EconomyAccount,i.user.id)
            if not a:a=EconomyAccount(user_id=i.user.id,balance=0,bank=0);db.add(a)
            total=x[2]*qty;a.balance+=total;row.quantity-=qty
            if row.quantity<=0:db.delete(row)
            db.commit();return f"💰 Sold **{x[1]} ×{qty}** for **{total:,} WC**."
    await i.followup.send(await db_run(do),ephemeral=True)

async def skills(i):
    level=await db_run(lambda:_level(i.user.id))
    lines=[f"{e} **{n}** • Lv {lv} • {en} energy • {'✅ Unlocked' if level>=lv else '🔒 Locked'}" for _,e,n,lv,en,_ in SKILLS]
    await i.response.send_message("✨ **RPG Skills**\n"+"\n".join(lines),ephemeral=True)
def _level(uid):
    with SessionLocal() as db:return profile(db,uid).level

async def quests(i):
    day=now().date().isoformat()
    def read():
        with SessionLocal() as db:
            q=db.get(RPGQuestState,i.user.id)
            if not q or q.day_key!=day:return 0,0,0,0,False
            return q.hunts,q.wins,q.kills,q.wc_earned,q.rewarded
    h,w,k,c,rewarded=await db_run(read)
    await i.response.send_message(f"🎯 **Daily RPG Quests**\n🏹 Hunts: **{min(h,3)}/3**\n🏆 PvP wins: **{min(w,1)}/1**\n☠️ Kills: **{min(k,5)}/5**\n💰 RPG earnings: **{min(c,2000):,}/2,000**\n\n{'✅ Reward claimed today.' if rewarded else 'Complete all four for 5,000 WC.'}",ephemeral=True)

BOSS_ROUNDS=(
 {"name":"Ancient Woods Dragon","emoji":"🐉","hp":250000,"attack":700,"defense":300,"prizes":(50000,30000,10000)},
 {"name":"Abyss Titan","emoji":"🌌","hp":400000,"attack":900,"defense":450,"prizes":(100000,75000,50000)},
 {"name":"Infernal Behemoth","emoji":"🔥","hp":600000,"attack":1100,"defense":600,"prizes":(150000,125000,100000)},
 {"name":"Celestial Devourer","emoji":"👁️","hp":800000,"attack":1300,"defense":750,"prizes":(200000,175000,150000)},
 {"name":"World-Ender","emoji":"☄️","hp":1000000,"attack":1500,"defense":900,"prizes":(250000,225000,200000)},
)
BOSS_PARTICIPATION_REWARDS=(50,100,500,1000,1500)

def _boss_embed(d,guild=None,done=False):
 hp=max(0,int(d["hp"]));mx=max(1,int(d["max_hp"]));pct=max(0,min(100,int(hp/mx*100)))
 e=discord.Embed(title=f"👑 WoodsClub RPG Boss • Round {d['round']}/5",
  description=f"{d['emoji']} **{d['name']}**\n❤️ **{hp:,}/{mx:,} HP**",
  color=0xD4AF37 if done else 0xB91C1C)
 e.add_field(name="Boss Health",value=f"{'█'*(pct//5)+'░'*(20-pct//5)} **{pct}%**",inline=False)
 lines=[]
 for n,(uid,damage) in enumerate(d.get("board",[]),1):
  m=guild.get_member(uid) if guild else None
  lines.append(f"{('🥇','🥈','🥉')[n-1] if n<=3 else '#'+str(n)} **{m.display_name if m else '<@'+str(uid)+'>'}** — **{damage:,}**")
 e.add_field(name="⚔️ Damage Leaderboard",value="\n".join(lines) if lines else "No attacks yet.",inline=False)
 p=d.get("prizes",BOSS_ROUNDS[d["round"]-1]["prizes"])
 e.add_field(name="🏆 Rewards",value=f"🥇 {p[0]:,} WC • 🥈 {p[1]:,} WC • 🥉 {p[2]:,} WC\n🎁 Each participant also gets a random 50–1,500 WC.",inline=False)
 e.add_field(name="Rules",value="Everyone can attack. Use /rpg rest to restore HP and energy.",inline=False)
 if done:e.add_field(name="Result",value=d.get("result_text","Boss defeated!")+"\n"+("Next round starts automatically." if d["round"]<5 else "All five rounds complete for today."),inline=False)
 e.set_footer(text=f"WoodsClub RPG • Event #{d['event_id']}" if d.get("event_id") else "WoodsClub RPG • Daily server event")
 return e

class BossView(discord.ui.View):
 def __init__(self,bid):
  super().__init__(timeout=None);self.bid=int(bid)
  b=discord.ui.Button(label="Attack Boss",style=discord.ButtonStyle.danger,emoji="⚔️",custom_id=f"wc_boss_attack:{bid}")
  b.callback=self.attack;self.add_item(b)
 async def attack(self,i):
  await i.response.defer(ephemeral=True)
  lock=_boss_attack_locks.setdefault(self.bid,asyncio.Lock())
  async with lock:
   await self._process_attack(i)
 async def _process_attack(self,i):
  today_key=datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()+":" 
  def work():
   with SessionLocal() as db:
    # SQLite ignores SELECT ... FOR UPDATE. Acquire a write reservation before
    # reading HP so two processes cannot calculate damage from the same value.
    if db.bind.dialect.name=="sqlite":
     db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    boss_query=db.query(RPGBoss).filter_by(id=self.bid)
    if db.bind.dialect.name!="sqlite":boss_query=boss_query.with_for_update()
    b=boss_query.first()
    if not b or b.status!="active":return {"error":"This boss round has ended."}
    if not b.day_key.startswith(today_key):
     b.status="expired";db.commit()
     return {"error":"This boss event has expired. Wait for today’s new event."}
    p=profile(db,i.user.id);maxhp,atk,pdef,spd=stats(db,p)
    if p.boss_hp is None:p.boss_hp=maxhp
    if p.boss_hp<=0:return {"error":"Your RPG HP is depleted. Use /rpg rest."}
    if p.energy<=0:return {"error":"You are exhausted. Use /rpg rest or an energy item."}
    # One authoritative HP value: never reconstruct it from the contribution
    # ledger and never write a stale ORM value back over this SQL update.
    # Read the authoritative persisted HP directly after acquiring the SQLite
    # write reservation. Do not trust a previously loaded ORM identity value.
    hp_before=int(db.execute(text(
     "SELECT hp FROM rpg_bosses WHERE id=:boss_id AND status='active'"
    ),{"boss_id":int(b.id)}).scalar_one())
    raw_damage=max(1,int(hit(atk,b.defense,min(.35,.05+spd/5000))[0]))
    updated=db.execute(text(
     "UPDATE rpg_bosses "
     "SET hp=CASE WHEN hp>:damage THEN hp-:damage ELSE 0 END "
     "WHERE id=:boss_id AND status='active' AND hp>0 "
     "RETURNING hp"
    ),{"damage":raw_damage,"boss_id":int(b.id)}).scalar_one_or_none()
    if updated is None:
     db.rollback()
     return {"error":"This boss round has already ended. Please use the latest boss message."}
    hp_after=int(updated)
    dmg=hp_before-hp_after
    # Keep the ORM object aligned with the exact value returned by SQLite.
    b.hp=hp_after
    if dmg<=0:
     db.rollback()
     return {"error":"This boss has no HP remaining. Please use the next round's message."}
    p.boss_damage=int(p.boss_damage or 0)+dmg
    # Persist each player's cumulative damage in the same transaction.
    dialect=db.bind.dialect.name
    if dialect=="sqlite":
     db.execute(text(
      "INSERT INTO rpg_boss_contributions (boss_id,user_id,damage) "
      "VALUES (:boss_id,:user_id,:damage) "
      "ON CONFLICT(boss_id,user_id) DO UPDATE SET "
      "damage=rpg_boss_contributions.damage+excluded.damage"
     ),{"boss_id":int(b.id),"user_id":int(i.user.id),"damage":dmg})
    elif dialect=="postgresql":
     db.execute(text(
      "INSERT INTO rpg_boss_contributions (boss_id,user_id,damage) "
      "VALUES (:boss_id,:user_id,:damage) "
      "ON CONFLICT (boss_id,user_id) DO UPDATE SET "
      "damage=rpg_boss_contributions.damage+EXCLUDED.damage"
     ),{"boss_id":int(b.id),"user_id":int(i.user.id),"damage":dmg})
    else:
     contribution=db.query(RPGBossContribution).filter_by(
      boss_id=b.id,user_id=i.user.id
     ).first()
     if contribution is None:
      db.add(RPGBossContribution(boss_id=b.id,user_id=i.user.id,damage=dmg))
     else:
      contribution.damage=int(contribution.damage or 0)+dmg
    db.flush()
    logger.info("RPG boss damage applied | boss_id=%s damage=%s hp_before=%s hp_after=%s db=%s",
     b.id,dmg,hp_before,hp_after,engine.url.database)
    incoming=monster_hit(b.attack,pdef,mult=.18);p.boss_hp=max(0,p.boss_hp-incoming)
    lost=min(p.energy,max(3,min(15,int(b.attack/100))));p.energy-=lost
    rnd=int(b.round_number or 1);prizes=BOSS_ROUNDS[rnd-1]["prizes"];done=hp_after<=0
    winners=[];bonuses=[];nextboss=None
    if done:
     b.status="defeated"
     people=db.query(RPGBossContribution).filter(RPGBossContribution.boss_id==b.id,RPGBossContribution.damage>0).order_by(RPGBossContribution.damage.desc(),RPGBossContribution.user_id.asc()).all()
     for rank,row in enumerate(people[:3]):
      amount=prizes[rank];acc=db.get(EconomyAccount,row.user_id)
      if not acc:acc=EconomyAccount(user_id=row.user_id,balance=0,bank=0);db.add(acc)
      acc.balance+=amount;winners.append((row.user_id,row.damage,amount))
     for row in people:
      amount=random.choice(BOSS_PARTICIPATION_REWARDS);acc=db.get(EconomyAccount,row.user_id)
      if not acc:acc=EconomyAccount(user_id=row.user_id,balance=0,bank=0);db.add(acc)
      acc.balance+=amount;bonuses.append((row.user_id,amount))
     if rnd<5:
      nr=rnd+1;cfg=BOSS_ROUNDS[nr-1]
      nb=RPGBoss(day_key=f"{b.day_key.rsplit(':',1)[0]}:{nr}",guild_id=b.guild_id,channel_id=b.channel_id,round_number=nr,
       name=cfg["name"],emoji=cfg["emoji"],max_hp=cfg["hp"],hp=cfg["hp"],attack=cfg["attack"],defense=cfg["defense"],status="active",ends_at=b.ends_at)
      db.add(nb);db.flush();db.refresh(nb)
      nextboss={"id":int(nb.id),"round":nr,"name":nb.name,"emoji":nb.emoji,"hp":nb.hp,"max_hp":nb.max_hp,"board":[],"prizes":BOSS_ROUNDS[nr-1]["prizes"],"event_id":int(nb.id)}
   rows=db.query(RPGBossContribution).filter_by(boss_id=b.id).order_by(RPGBossContribution.damage.desc(),RPGBossContribution.user_id.asc()).limit(10).all()
   out={"damage":dmg,"hp_before":hp_before,"boss_id":int(b.id),"incoming":incoming,"lost":lost,"player_hp":p.boss_hp,"maxhp":maxhp,"energy":p.energy,
    "hp":b.hp,"max_boss_hp":b.max_hp,"done":done,"round":rnd,"name":b.name,"emoji":b.emoji,"prizes":prizes,
    "board":[(x.user_id,x.damage) for x in rows],"winners":winners,"bonuses":bonuses,"next":nextboss,"channel_id":b.channel_id}
   db.commit()
   # HP, defeat status, rewards and next-round creation are committed
   # together above. Never modify boss HP in a separate post-commit transaction.
   logger.info("RPG boss state committed | boss_id=%s hp=%s/%s defeated=%s next_boss_id=%s",
    out["boss_id"],out["hp"],out["max_boss_hp"],out["done"],
    out["next"]["id"] if out["next"] else None)
   return out
  r=await db_run(work)
  if "error" in r:return await i.followup.send(r["error"],ephemeral=True)
  result=f"<@{i.user.id}> dealt **{r['damage']:,}** damage. Counterattack: **{r['incoming']:,} HP**; energy lost: **{r['lost']}**.\nYour HP: **{r['player_hp']:,}/{r['maxhp']:,}** • Energy: **{r['energy']}/100**."
  if r["done"]:
   podium="\n".join(f"#{n} <@{u}> — {dmg:,} damage • +{prize:,} WC" for n,(u,dmg,prize) in enumerate(r["winners"],1)) or "No podium finishers."
   bonus="\n".join(f"<@{u}> +{v:,} WC" for u,v in r["bonuses"][:12])
   result+=f"\n\n🏆 ROUND {r['round']} DEFEATED\n{podium}"
   if bonus:result+="\n\n🎁 Participation bonuses\n"+bonus
   if len(r["bonuses"])>12:result+=f"\n…and {len(r['bonuses'])-12} more received bonuses."
  d={"round":r["round"],"name":r["name"],"emoji":r["emoji"],"hp":r["hp"],"max_hp":r["max_boss_hp"],"board":r["board"],"prizes":r["prizes"],"result_text":result,"event_id":self.bid}
  if i.message:
   # Publish the exact state committed by this attack. Do not open a second
   # SQLite write transaction just to refresh the message: that transaction
   # could contend with another interaction and leave the public embed stale.
   latest_data={"round":r["round"],"name":r["name"],"emoji":r["emoji"],
    "hp":int(r["hp"]),"max_hp":int(r["max_boss_hp"]),"board":r["board"],
    "prizes":r["prizes"],"result_text":result,"event_id":r["boss_id"]}
   try:
    await i.message.edit(embed=_boss_embed(latest_data,i.guild,r["done"]),
     view=None if r["done"] else self)
    logger.info("RPG boss state published | boss_id=%s message_id=%s hp=%s/%s defeated=%s",
     r["boss_id"],i.message.id,r["hp"],r["max_boss_hp"],r["done"])
   except discord.NotFound:
    logger.exception("RPG boss message missing | boss_id=%s message_id=%s",self.bid,i.message.id)
   except discord.HTTPException:
    logger.exception("RPG boss embed edit failed | boss_id=%s message_id=%s",self.bid,i.message.id)
  if r["done"] and r["next"]:
   channel=i.channel
   if channel is None and r["channel_id"]:
    channel=i.client.get_channel(r["channel_id"])
    if channel is None:
     try:channel=await i.client.fetch_channel(r["channel_id"])
     except Exception:channel=None
   if channel:await channel.send(embed=_boss_embed(r["next"],i.guild),view=BossView(r["next"]["id"]))
  await i.followup.send(f"⚔️ **{r['name']} — Round {r['round']}/5 • Event #{r['boss_id']}**\nDamage dealt: **{r['damage']:,}** • Boss HP transition: **{r['hp_before']:,} → {r['hp']:,}/{r['max_boss_hp']:,}**\nCounterattack: **{r['incoming']:,} HP** • Energy lost: **{r['lost']}**\nYour HP: **{r['player_hp']:,}/{r['maxhp']:,}** • Energy: **{r['energy']}/100**",ephemeral=True)

async def boss(i):
 if not i.guild:return await i.response.send_message("Use this command inside a server.",ephemeral=True)
 member=i.user;names={x.name.casefold() for x in getattr(member,"roles",[])}
 staff={"mod","mods","moderator","moderators","helper","helpers","admin","administrator","administrators"}
 ok=(member.id==i.guild.owner_id or member.guild_permissions.administrator or member.guild_permissions.manage_guild or member.guild_permissions.manage_messages or bool(names&staff))
 if not ok:return await i.response.send_message("🔒 Only the server owner, admins, moderators, and helpers can start this event.",ephemeral=True)
 await i.response.defer()
 day=datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat();gid=i.guild.id;cid=i.channel_id
 def create_or_reuse():
  with SessionLocal() as db:
   # Original WoodsClub behaviour: one shared world boss per server per day.
   # Five rounds are stages of the same daily event.
   prefix=f"{day}:{gid}:"
   todays=(db.query(RPGBoss).filter(
    RPGBoss.guild_id==gid,RPGBoss.day_key.like(prefix+"%")
   ).order_by(RPGBoss.id.desc()).all())
   active=next((row for row in todays if row.status=="active"),None)
   if active and int(active.hp)<=0 and int(active.round_number or 1)<5:
    # Recover events whose HP reached zero but whose old post-commit workaround
    # failed to set status/insert the next round.
    active.status="defeated"
    nr=int(active.round_number or 1)+1
    cfg=BOSS_ROUNDS[nr-1]
    next_key=f"{day}:{gid}:{nr}"
    nb=db.query(RPGBoss).filter_by(day_key=next_key).first()
    if nb is None:
     nb=RPGBoss(day_key=next_key,guild_id=gid,channel_id=active.channel_id or cid,
      round_number=nr,name=cfg["name"],emoji=cfg["emoji"],max_hp=cfg["hp"],hp=cfg["hp"],
      attack=cfg["attack"],defense=cfg["defense"],status="active",ends_at=active.ends_at)
     db.add(nb)
    db.commit()
    db.refresh(nb)
    return {"id":int(nb.id),"event_id":day,"round":nr,"name":nb.name,"emoji":nb.emoji,
     "hp":int(nb.hp),"max_hp":int(nb.max_hp),"board":[],"prizes":cfg["prizes"],"reused":False}
   if active:
    for duplicate in todays:
     if duplicate.id!=active.id and duplicate.status=="active":
      duplicate.status="expired"
    db.commit()
    rows=db.query(RPGBossContribution).filter_by(boss_id=active.id).order_by(
     RPGBossContribution.damage.desc(),RPGBossContribution.user_id.asc()
    ).limit(10).all()
    round_no=max(1,min(5,int(active.round_number or 1)))
    return {"id":int(active.id),"event_id":day,"round":round_no,
     "name":active.name,"emoji":active.emoji,"hp":int(active.hp),
     "max_hp":int(active.max_hp),"board":[(int(x.user_id),int(x.damage)) for x in rows],
     "prizes":BOSS_ROUNDS[round_no-1]["prizes"],"reused":True}
   latest=todays[0] if todays else None
   if latest:
    if int(latest.round_number or 1)>=5 and latest.status=="defeated":
     return {"completed":True}
    return {"ended":True}
   cfg=BOSS_ROUNDS[0]
   key=f"{day}:{gid}:1"
   boss=RPGBoss(day_key=key,guild_id=gid,channel_id=cid,round_number=1,
    name=cfg["name"],emoji=cfg["emoji"],max_hp=cfg["hp"],hp=cfg["hp"],
    attack=cfg["attack"],defense=cfg["defense"],status="active",
    ends_at=now()+timedelta(days=1))
   db.add(boss);db.commit()
   return {"id":int(boss.id),"event_id":day,"round":1,"name":boss.name,
    "emoji":boss.emoji,"hp":int(boss.hp),"max_hp":int(boss.max_hp),
    "board":[],"prizes":cfg["prizes"],"reused":False}

 d=await db_run(create_or_reuse)
 if d.get("completed"):
  return await i.followup.send("🏁 Today's five-round WoodsClub boss event is already complete. A new event will be available tomorrow.")
 if d.get("ended"):
  return await i.followup.send("Today's WoodsClub boss event has ended. It will reset tomorrow.")
 await i.followup.send(embed=_boss_embed(d,i.guild),view=BossView(d["id"]))

async def _daily_boss_reset_loop(bot):
    """Create a fresh round-one event at midnight India time for servers that configured one."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        today=datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
        def create_daily():
            created=[]
            with SessionLocal() as db:
                previous=db.query(RPGBoss).filter(RPGBoss.channel_id.isnot(None)).order_by(RPGBoss.id.desc()).all()
                seen=set()
                for old in previous:
                    gid=old.guild_id
                    if not gid or gid in seen:continue
                    seen.add(gid)
                    prefix=f"{today}:{gid}:"
                    stale=db.query(RPGBoss).filter(RPGBoss.guild_id==gid,RPGBoss.status=="active",~RPGBoss.day_key.like(prefix+"%")).all()
                    for row in stale:row.status="expired"
                    key=f"{today}:{gid}:1"
                    # Do not create a second daily boss if /rpg boss already
                    # started today's event using the manual command.
                    if db.query(RPGBoss).filter(
                        RPGBoss.guild_id==gid,RPGBoss.day_key.like(prefix+"%")
                    ).first():continue
                    cfg=BOSS_ROUNDS[0]
                    row=RPGBoss(day_key=key,guild_id=gid,channel_id=old.channel_id,round_number=1,
                        name=cfg["name"],emoji=cfg["emoji"],max_hp=cfg["hp"],hp=cfg["hp"],
                        attack=cfg["attack"],defense=cfg["defense"],status="active",
                        ends_at=now()+timedelta(days=1))
                    db.add(row);db.flush()
                    created.append({"id":row.id,"channel_id":row.channel_id,"round":1,
                        "name":row.name,"emoji":row.emoji,"hp":row.hp,"max_hp":row.max_hp,
                        "board":[],"prizes":cfg["prizes"],"guild_id":gid})
                db.commit()
            return created
        try:
            for event in await db_run(create_daily):
                channel=bot.get_channel(event["channel_id"])
                if channel is None:
                    try:channel=await bot.fetch_channel(event["channel_id"])
                    except Exception:channel=None
                if channel:
                    guild=bot.get_guild(event["guild_id"])
                    await channel.send(embed=_boss_embed(event,guild),view=BossView(event["id"]))
        except Exception:
            logger.exception("Daily RPG boss reset failed")
        await asyncio.sleep(60)


async def leaderboard(i):
    await i.response.defer()
    rows=await db_run(lambda:_top())
    lines=[]
    for n,(uid,lv,xp,wins) in enumerate(rows,1):
        u=i.guild.get_member(uid) if i.guild else None
        if not u:
            try:u=await i.client.fetch_user(uid)
            except Exception:u=None
        lines.append(f"**#{n}** {u.mention if u else f'<@{uid}>'} • Lv **{lv}** • {xp} XP • {wins} wins")
    await i.followup.send("🏆 **WoodsClub RPG Leaderboard**\n"+"\n".join(lines) if lines else "No RPG players yet.")
def _top():
    with SessionLocal() as db:return [(p.user_id,p.level,p.xp,p.wins) for p in db.query(RPGProfile).order_by(RPGProfile.level.desc(),RPGProfile.xp.desc(),RPGProfile.wins.desc()).limit(10).all()]

def register_rpg(bot):
    ensure_rpg_store()
    migrate_legacy_rpg_equipment()
    # Re-register active boss buttons after a bot restart.
    with SessionLocal() as db:
        for active_boss in db.query(RPGBoss).filter_by(status="active").all():
            bot.add_view(BossView(active_boss.id))
    if not getattr(bot,"_wc_boss_daily_task",None):
        bot._wc_boss_daily_task=bot.loop.create_task(_daily_boss_reset_loop(bot))
    group=app_commands.Group(name="rpg",description="WoodsClub RPG: hunt, battle, equipment, skills and bosses")
    @group.command(name="profile",description="View your RPG character")
    async def _profile(i):await rpg_profile(i)
    @group.command(name="hunt",description="Hunt a monster for WC, XP and loot")
    async def _hunt(i):await hunt(i)
    @group.command(name="rest",description="Rest at camp to restore 20 RPG energy")
    async def _rest(i):await rpg_rest(i)
    @group.command(name="use",description="Use food or a potion to restore RPG energy")
    @app_commands.describe(item="Recovery item from your inventory")
    @app_commands.choices(item=choices(RPG_RECOVERY_ITEMS))
    async def _use(i,item:str):await rpg_use(i,item)
    @group.command(name="battle",description="Challenge another player to an RPG battle")
    @app_commands.describe(opponent="Player to challenge",bet="Optional WC bet per player")
    async def _battle(i,opponent:discord.User,bet:int=0):await challenge(i,opponent,bet)
    @group.command(name="equipment",description="View all RPG equipment")
    async def _equipment(i):await rpg_equipment(i)
    @group.command(name="equip",description="Equip an RPG item you own")
    @app_commands.describe(item="Equipment")
    @app_commands.autocomplete(item=equipment_autocomplete)
    async def _equip(i,item:str):await equip(i,item)
    @group.command(name="forge",description="Forge RPG equipment from loot")
    @app_commands.describe(item="Equipment to forge")
    @app_commands.autocomplete(item=equipment_autocomplete)
    async def _forge(i,item:str):await forge(i,item)
    @group.command(name="sell",description="Sell RPG loot for WC")
    @app_commands.describe(item="Loot",quantity="Quantity")
    @app_commands.autocomplete(item=loot_autocomplete)
    async def _sell(i,item:str,quantity:int=1):await sell(i,item,quantity)
    @group.command(name="skills",description="View RPG skills")
    async def _skills(i):await skills(i)
    @group.command(name="quests",description="View daily RPG quests")
    async def _quests(i):await quests(i)
    @group.command(name="boss",description="Start today's five-round server boss event")
    async def _boss(i):await boss(i)
    bot.tree.add_command(group)

    @bot.tree.command(name="hunt",description="Hunt a monster for WC, XP and loot")
    async def hunt_alias(i):await hunt(i)
