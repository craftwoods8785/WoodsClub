from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from shared.config import DATABASE_URL, ROOT

url = DATABASE_URL
if url.startswith("sqlite:///"):
    p = url.removeprefix("sqlite:///")
    if not p.startswith("/"):
        p = str(ROOT / p)
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{p}"
elif url.startswith("postgres://"):
    url = url.replace("postgres://", "postgresql+psycopg://", 1)
elif url.startswith("postgresql://"):
    url = url.replace("postgresql://", "postgresql+psycopg://", 1)
elif url.startswith("postgresql+psycopg2://"):
    url = url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)

if url.startswith("sqlite"):
    connect_args = {"check_same_thread": False}
else:
    # Neon and some PostgreSQL poolers reject startup options passed through
    # libpq. Keep the connection arguments portable across direct and pooled
    # Neon URLs; connect_timeout still bounds connection establishment.
    connect_args = {
        "connect_timeout": 10,
    }

# Keep SQLite on its dialect defaults. Passing pool_size=None is not
# valid for QueuePool on recent SQLAlchemy releases and prevents the app from
# importing when using the local fallback database.
engine_options = {
    "pool_pre_ping": True,
    "connect_args": connect_args,
}
if url.startswith("sqlite"):
    engine_options["pool_recycle"] = -1
else:
    # Keep PostgreSQL/Neon pools small and bound connection acquisition.
    engine_options.update(
        pool_recycle=300,
        pool_timeout=5,
        pool_size=3,
        max_overflow=2,
    )

engine = create_engine(url, **engine_options)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


def _migrate_legacy_schema():
    """
    Bring older WoodsClub databases forward without deleting existing data.

    SQLAlchemy create_all() creates missing tables but does not add newly
    introduced columns to tables that already exist, so we explicitly add
    missing columns here.
    """
    inspector = inspect(engine)

    # Five-round daily boss events add channel/round metadata to existing rows.
    if "rpg_bosses" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("rpg_bosses")}
        with engine.begin() as connection:
            if "guild_id" not in columns:
                connection.execute(text("ALTER TABLE rpg_bosses ADD COLUMN guild_id BIGINT"))
            if "channel_id" not in columns:
                connection.execute(text("ALTER TABLE rpg_bosses ADD COLUMN channel_id BIGINT"))
            if "round_number" not in columns:
                connection.execute(text("ALTER TABLE rpg_bosses ADD COLUMN round_number INTEGER NOT NULL DEFAULT 1"))
            if engine.dialect.name == "postgresql":
                connection.execute(text("ALTER TABLE rpg_bosses ALTER COLUMN day_key TYPE VARCHAR(100)"))

    if "polls" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("polls")}
        if "ends_at" not in columns:
            with engine.begin() as connection:
                column_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
                connection.execute(text(f"ALTER TABLE polls ADD COLUMN ends_at {column_type}"))

    if "shop_items" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("shop_items")}

        if "created_at" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(
                        text(
                            "ALTER TABLE shop_items "
                            "ADD COLUMN created_at TIMESTAMP WITH TIME ZONE "
                            "DEFAULT CURRENT_TIMESTAMP"
                        )
                    )
                else:
                    connection.execute(
                        text(
                            "ALTER TABLE shop_items "
                            "ADD COLUMN created_at DATETIME"
                        )
                    )
        # Global shop items gained categories and food hunger restoration.
        if "category" not in columns:
            with engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE shop_items ADD COLUMN category VARCHAR(30) NOT NULL DEFAULT 'other'"
                ))
        if "food_restore" not in columns:
            with engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE shop_items ADD COLUMN food_restore INTEGER NOT NULL DEFAULT 0"
                ))

    # player_progress gained the messages counter after the original database
    # was created. create_all() does not add columns to existing tables.
    if "player_progress" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("player_progress")}
        if "messages" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text(
                        "ALTER TABLE player_progress ADD COLUMN messages INTEGER NOT NULL DEFAULT 0"
                    ))
                else:
                    connection.execute(text(
                        "ALTER TABLE player_progress ADD COLUMN messages INTEGER DEFAULT 0"
                    ))
        with engine.begin() as connection:
            connection.execute(text(
                "UPDATE player_progress SET xp = 0 WHERE xp IS NULL"
            ))
            connection.execute(text(
                "UPDATE player_progress SET level = 1 WHERE level IS NULL"
            ))
            connection.execute(text(
                "UPDATE player_progress SET messages = 0 WHERE messages IS NULL"
            ))

    # Phase 1 progression tables gained columns after the original database
    # was already deployed. Keep existing data and bring the live PostgreSQL
    # schema up to the current ORM model.
    if "player_progress" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("player_progress")}
        if "updated_at" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text(
                        "ALTER TABLE player_progress ADD COLUMN updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP"
                    ))
                else:
                    connection.execute(text(
                        "ALTER TABLE player_progress ADD COLUMN updated_at DATETIME"
                    ))

    if "achievements" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("achievements")}
        additions = [
            ("code", "VARCHAR(60)"),
            ("xp_reward", "INTEGER NOT NULL DEFAULT 0"),
            ("coin_reward", "INTEGER NOT NULL DEFAULT 0"),
        ]
        for column_name, column_sql in additions:
            if column_name not in columns:
                with engine.begin() as connection:
                    connection.execute(text(
                        f"ALTER TABLE achievements ADD COLUMN {column_name} {column_sql}"
                    ))

        # Give legacy achievement rows stable codes so the current progression
        # logic can safely query them.
        code_map = {
            "First Steps": "first_steps",
            "Woods Explorer": "woods_explorer",
            "Woods Member": "woods_member",
            "Active Member": "active_member",
            "Community Builder": "community_builder",
            "Woods Warrior": "woods_warrior",
            "Woods Legend": "woods_legend",
            "Forest Master": "forest_master",
        }
        with engine.begin() as connection:
            for name, code in code_map.items():
                connection.execute(
                    text("UPDATE achievements SET code = :code WHERE name = :name AND (code IS NULL OR code = '')"),
                    {"code": code, "name": name},
                )
            connection.execute(text(
                "UPDATE achievements SET code = 'legacy_' || id::text WHERE code IS NULL OR code = ''"
                if engine.dialect.name == "postgresql"
                else "UPDATE achievements SET code = 'legacy_' || CAST(id AS TEXT) WHERE code IS NULL OR code = ''"
            ))

    if "mystery_chest_claims" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("mystery_chest_claims")}
        if "claimed_at" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text(
                        "ALTER TABLE mystery_chest_claims ADD COLUMN claimed_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP"
                    ))
                else:
                    connection.execute(text(
                        "ALTER TABLE mystery_chest_claims ADD COLUMN claimed_at DATETIME"
                    ))
            with engine.begin() as connection:
                connection.execute(text(
                    "UPDATE mystery_chest_claims SET claimed_at = CURRENT_TIMESTAMP WHERE claimed_at IS NULL"
                ))

    # giveaways gained optional role restrictions and custom embed messages.
    if "giveaways" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("giveaways")}
        additions = [
            ("required_role_id", "BIGINT" if engine.dialect.name == "postgresql" else "INTEGER"),
            ("custom_message", "VARCHAR(1000)"),
            ("winner_ids", "JSON DEFAULT '[]'::json" if engine.dialect.name == "postgresql" else "JSON"),
        ]
        for column_name, column_sql in additions:
            if column_name not in columns:
                with engine.begin() as connection:
                    connection.execute(text(
                        f"ALTER TABLE giveaways ADD COLUMN {column_name} {column_sql}"
                    ))
        with engine.begin() as connection:
            if engine.dialect.name == "postgresql":
                connection.execute(text(
                    "UPDATE giveaways SET winner_ids = '[]'::json WHERE winner_ids IS NULL"
                ))
            else:
                connection.execute(text(
                    "UPDATE giveaways SET winner_ids = '[]' WHERE winner_ids IS NULL"
                ))

    # custom_commands gained creator ownership so Premium expiry can disable
    # only the commands created by the expired Premium user.
    if "custom_commands" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("custom_commands")}

        if "created_by" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text(
                        "ALTER TABLE custom_commands ADD COLUMN created_by BIGINT"
                    ))
                else:
                    connection.execute(text(
                        "ALTER TABLE custom_commands ADD COLUMN created_by INTEGER"
                    ))

        # Legacy commands have no known Premium owner. Keep them disabled
        # until a Premium user saves them again.
        with engine.begin() as connection:
            connection.execute(text(
                "UPDATE custom_commands SET enabled = FALSE WHERE created_by IS NULL"
            ))

    # tickets gained multi-type and call-button fields. Existing rows remain valid.
    if "tickets" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("tickets")}
        additions = [
            ("ticket_type_id", "VARCHAR(100)" if engine.dialect.name == "postgresql" else "VARCHAR(100)"),
            ("ticket_message_id", "BIGINT" if engine.dialect.name == "postgresql" else "INTEGER"),
            ("call_enabled", "BOOLEAN NOT NULL DEFAULT FALSE" if engine.dialect.name == "postgresql" else "BOOLEAN DEFAULT 0"),
            ("call_requested_at", "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"),
        ]
        for column_name, column_sql in additions:
            if column_name not in columns:
                with engine.begin() as connection:
                    connection.execute(text(
                        f"ALTER TABLE tickets ADD COLUMN {column_name} {column_sql}"
                    ))

    # World boss combat gained persistent player HP; preserve existing RPG profiles.
    if "rpg_profiles" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("rpg_profiles")}
        if "boss_hp" not in columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE rpg_profiles ADD COLUMN boss_hp INTEGER"))

    # RPG energy recovery gained a persistent rest cooldown. Existing progress remains intact.
    if "rpg_profiles" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("rpg_profiles")}
        if "last_rest" not in columns:
            column_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
            with engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE rpg_profiles ADD COLUMN last_rest {column_type}"))

    # RPG loadouts gained a persistent pet slot. Existing loadouts remain valid.
    if "rpg_loadouts" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("rpg_loadouts")}
        if "pet" not in columns:
            with engine.begin() as connection:
                connection.execute(text(
                    "ALTER TABLE rpg_loadouts ADD COLUMN pet VARCHAR(80)"
                ))

    # users gained separate Discord username/cache metadata so the website can
    # resolve leaderboard identities without hitting Discord on every page view.
    if "users" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("users")}
        additions = [
            ("discord_username", "VARCHAR(120)"),
            ("profile_fetched_at", "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"),
        ]
        for column_name, column_sql in additions:
            if column_name not in columns:
                with engine.begin() as connection:
                    connection.execute(text(
                        f"ALTER TABLE users ADD COLUMN {column_name} {column_sql}"
                    ))

    # server_configs gained embed JSON fields after the original database
    # schema was created. Existing rows must receive usable empty objects.
    if "server_configs" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("server_configs")}

        if "welcome_embed" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(
                        text(
                            "ALTER TABLE server_configs "
                            "ADD COLUMN welcome_embed JSON DEFAULT '{}'::json"
                        )
                    )
                else:
                    connection.execute(
                        text(
                            "ALTER TABLE server_configs "
                            "ADD COLUMN welcome_embed JSON"
                        )
                    )

        if "leave_embed" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(
                        text(
                            "ALTER TABLE server_configs "
                            "ADD COLUMN leave_embed JSON DEFAULT '{}'::json"
                        )
                    )
                else:
                    connection.execute(
                        text(
                            "ALTER TABLE server_configs "
                            "ADD COLUMN leave_embed JSON"
                        )
                    )

        # Ensure old rows have dictionaries instead of NULL.
        with engine.begin() as connection:
            if engine.dialect.name == "postgresql":
                connection.execute(
                    text(
                        "UPDATE server_configs "
                        "SET welcome_embed = '{}'::json "
                        "WHERE welcome_embed IS NULL"
                    )
                )
                connection.execute(
                    text(
                        "UPDATE server_configs "
                        "SET leave_embed = '{}'::json "
                        "WHERE leave_embed IS NULL"
                    )
                )


def _seed_phase1_data():
    """Seed the current global achievement definitions without deleting data."""
    from .models import Achievement

    definitions = [
        ("first_steps", "First Steps", "Send your first WoodsClub message.", 25, 100),
        ("woods_explorer", "Woods Explorer", "Reach 100 global XP.", 50, 250),
        ("woods_member", "Woods Member", "Send 7 messages.", 75, 500),
        ("active_member", "Active Member", "Send 100 messages.", 150, 1000),
        ("community_builder", "Community Builder", "Reach 500 XP.", 250, 1500),
        ("woods_warrior", "Woods Warrior", "Reach level 10.", 500, 2500),
        ("woods_legend", "Woods Legend", "Reach level 25.", 1000, 5000),
        ("forest_master", "Forest Master", "Reach 10,000 XP.", 2500, 10000),
    ]

    with SessionLocal() as db:
        for code, name, description, xp_reward, coin_reward in definitions:
            row = db.query(Achievement).filter_by(code=code).first()
            if not row:
                row = db.query(Achievement).filter_by(name=name).first()
            if row:
                row.code = code
                row.name = name
                row.description = description
                row.xp_reward = xp_reward
                row.coin_reward = coin_reward
            else:
                db.add(Achievement(
                    code=code,
                    name=name,
                    description=description,
                    xp_reward=xp_reward,
                    coin_reward=coin_reward,
                ))
        db.commit()


def _repair_user_achievement_fk():
    """
    Repair the achievement foreign key on upgraded databases.

    An older WoodsClub schema pointed user_achievements.achievement_id at
    legacy_achievements. The current ORM correctly points at achievements,
    but PostgreSQL keeps the old constraint after create_all(). Repair it
    once at startup so achievement unlocks cannot break message processing
    or commands such as /daily.
    """
    if "user_achievements" not in inspect(engine).get_table_names():
        return

    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            constraints = connection.execute(text(
                """
                SELECT tc.constraint_name, ccu.table_name AS foreign_table_name
                FROM information_schema.table_constraints AS tc
                JOIN information_schema.constraint_column_usage AS ccu
                  ON tc.constraint_name = ccu.constraint_name
                 AND tc.table_schema = ccu.table_schema
                WHERE tc.table_schema = current_schema()
                  AND tc.table_name = 'user_achievements'
                  AND tc.constraint_type = 'FOREIGN KEY'
                """
            )).mappings().all()

            for row in constraints:
                if row["foreign_table_name"] != "achievements":
                    connection.execute(text(
                        f'ALTER TABLE user_achievements DROP CONSTRAINT "{row["constraint_name"]}"'
                    ))

            # Remove orphaned unlock rows before adding the correct FK.
            connection.execute(text(
                """
                DELETE FROM user_achievements ua
                WHERE NOT EXISTS (
                    SELECT 1 FROM achievements a
                    WHERE a.id = ua.achievement_id
                )
                """
            ))

            correct_fk = connection.execute(text(
                """
                SELECT 1
                FROM information_schema.table_constraints AS tc
                JOIN information_schema.constraint_column_usage AS ccu
                  ON tc.constraint_name = ccu.constraint_name
                 AND tc.table_schema = ccu.table_schema
                WHERE tc.table_schema = current_schema()
                  AND tc.table_name = 'user_achievements'
                  AND tc.constraint_type = 'FOREIGN KEY'
                  AND ccu.table_name = 'achievements'
                LIMIT 1
                """
            )).first()

            if not correct_fk:
                connection.execute(text(
                    """
                    ALTER TABLE user_achievements
                    ADD CONSTRAINT fk_user_achievements_achievement_id
                    FOREIGN KEY (achievement_id) REFERENCES achievements(id)
                    """
                ))
        return

    # SQLite cannot drop a foreign-key constraint in place. Rebuild the
    # table only when an old deployment actually points at legacy_achievements.
    foreign_keys = inspect(engine).get_foreign_keys("user_achievements")
    if any(fk.get("referred_table") != "achievements" for fk in foreign_keys):
        with engine.begin() as connection:
            connection.execute(text("PRAGMA foreign_keys=OFF"))
            connection.execute(text(
                """
                CREATE TABLE user_achievements_fixed (
                    user_id INTEGER NOT NULL,
                    achievement_id INTEGER NOT NULL,
                    unlocked_at DATETIME,
                    PRIMARY KEY (user_id, achievement_id),
                    FOREIGN KEY (achievement_id) REFERENCES achievements(id)
                )
                """
            ))
            connection.execute(text(
                """
                INSERT OR IGNORE INTO user_achievements_fixed (user_id, achievement_id, unlocked_at)
                SELECT ua.user_id, ua.achievement_id, ua.unlocked_at
                FROM user_achievements ua
                JOIN achievements a ON a.id = ua.achievement_id
                """
            ))
            connection.execute(text("DROP TABLE user_achievements"))
            connection.execute(text("ALTER TABLE user_achievements_fixed RENAME TO user_achievements"))
            connection.execute(text("PRAGMA foreign_keys=ON"))


def init_db():
    from . import models  # noqa: F401

    Base.metadata.create_all(engine)
    _migrate_legacy_schema()
    _seed_phase1_data()
    _repair_user_achievement_fk()
