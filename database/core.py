from pathlib import Path
from sqlalchemy import create_engine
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

engine = create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

class Base(DeclarativeBase):
    pass

def init_db():
    from . import models  # noqa: F401
    Base.metadata.create_all(engine)
