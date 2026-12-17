from sqlalchemy import Connection, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from database.models import Base


def _create_tables(sync_conn: Connection) -> None:
    """Helper synchronous function for proper typing."""
    Base.metadata.create_all(sync_conn)
    _add_missing_columns(sync_conn)


def _add_missing_columns(sync_conn: Connection) -> None:
    """create_all() never alters existing tables; add columns introduced after first deploy."""
    inspector = inspect(sync_conn)
    columns = {c["name"] for c in inspector.get_columns("prescriptions")}
    if "last_reminder_message_id" not in columns:
        sync_conn.execute(text("ALTER TABLE prescriptions ADD COLUMN last_reminder_message_id BIGINT"))

    medicine_columns = {c["name"] for c in inspector.get_columns("medicines")}
    if "interval_days" not in medicine_columns:
        sync_conn.execute(text("ALTER TABLE medicines ADD COLUMN interval_days INTEGER NOT NULL DEFAULT 1"))
    if "interval_anchor" not in medicine_columns:
        sync_conn.execute(text("ALTER TABLE medicines ADD COLUMN interval_anchor DATE"))


async def init_db(database_url: str) -> async_sessionmaker:
    """Initializes the database connection and creates the tables.
    Returns the session_factory for use in middleware."""
    engine = create_async_engine(
        database_url,
        echo=False,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=3600,
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    # Automatically create the tables on first run
    async with engine.begin() as conn:
        await conn.run_sync(_create_tables)
    return session_factory
