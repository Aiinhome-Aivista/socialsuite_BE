from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,   # recover dropped MySQL connections
    pool_recycle=3600,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def get_db():
    """FastAPI dependency that yields a DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema_updates() -> None:
    """Safely adds new columns to existing tables when migrations aren't used."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    if "oauth_states" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("oauth_states")}
        with engine.begin() as conn:
            if "redirect_uri" not in existing_cols:
                conn.execute(text("ALTER TABLE oauth_states ADD COLUMN redirect_uri VARCHAR(500) NULL"))
            if "frontend_origin" not in existing_cols:
                conn.execute(text("ALTER TABLE oauth_states ADD COLUMN frontend_origin VARCHAR(500) NULL"))
