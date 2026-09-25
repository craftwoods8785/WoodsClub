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
    # Never let a Render deploy wait indefinitely for PostgreSQL.
    # statement_timeout also prevents schema migration/inspection from
    # hanging forever on a locked database.
    connect_args = {
        "connect_timeout": 10,
        "options": "-c statement_timeout=15000 -c lock_timeout=5000",
    }

engine = create_engine(
    url,
    pool_pre_ping=True,
    pool_size=3 if not url.startswith("sqlite") else None,
    max_overflow=2 if not url.startswith("sqlite") else None,
    connect_args=connect_args,
)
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

    # bot_status gained a safe FRIDAY readiness flag. The API key itself is never stored.
    if "bot_status" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("bot_status")}
        if "friday_configured" not in columns:
            with engine.begin() as connection:
                if engine.dialect.name == "postgresql":
                    connection.execute(text(
                        "ALTER TABLE bot_status ADD COLUMN friday_configured BOOLEAN NOT NULL DEFAULT FALSE"
                    ))
                else:
                    connection.execute(text(
                        "ALTER TABLE bot_status ADD COLUMN friday_configured BOOLEAN DEFAULT 0"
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


def init_db():
    from . import models  # noqa: F401

    Base.metadata.create_all(engine)
    _migrate_legacy_schema()
