from contextlib import contextmanager
from datetime import datetime
from os import getenv
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import Session

from .calendar import seed_calendars
from .catalog import CATALOG, CATEGORIES, COLLECTION
from .models import Base, Clock, Notice, Product


def build_engine(url):
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")

    @event.listens_for(engine, "checkin")
    def release_budget(connection, record):
        if record.info.pop("budget", None) and connection is not None:
            connection.execute("DETACH DATABASE budget")

    return engine


@contextmanager
def transaction(engine, *, write=False):
    with Session(engine) as db, db.begin():
        db.connection().exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def upgrade_schema(connection):
    inspector = inspect(connection)
    additions = {
        "profile_events": {"category": "VARCHAR", "mandatory": "BOOLEAN NOT NULL DEFAULT 1"},
        "calendar_entries": {"event_data": "JSON"},
        "ledger": {"event_data": "JSON"},
        "orders": {"received_on": "DATE"},
    }
    for table, columns in additions.items():
        existing = {column["name"] for column in inspector.get_columns(table)}
        for name, definition in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    if "exported" not in {column["name"] for column in inspector.get_columns("posting_details")}:
        # Older links may refer to pre-existing Aisha operations. Never delete
        # them during a rewind unless Partly explicitly recorded the export.
        connection.exec_driver_sql(
            "ALTER TABLE posting_details ADD COLUMN exported BOOLEAN NOT NULL DEFAULT 0"
        )
        if inspector.has_table("event_categories"):
            connection.exec_driver_sql("""
                UPDATE profile_events SET category = (
                    SELECT category FROM event_categories WHERE event_id = profile_events.id
                ) WHERE category IS NULL AND id IN (SELECT event_id FROM event_categories)
            """)
        connection.exec_driver_sql("""
            UPDATE profile_events SET kind = 'expense', mandatory = 0 WHERE kind = 'optional'
        """)
        connection.exec_driver_sql("""
            UPDATE profile_events SET category = (
                SELECT category FROM posting_details
                WHERE event_id = profile_events.id AND category IS NOT NULL
                ORDER BY ledger_id DESC LIMIT 1
            ) WHERE category IS NULL AND status = 'recorded'
                AND id IN (SELECT event_id FROM posting_details WHERE category IS NOT NULL)
        """)

    # SQLite cannot relax NOT NULL on installment_id with ADD COLUMN.
    if "order_id" not in {column["name"] for column in inspector.get_columns("notices")}:
        sequence = connection.exec_driver_sql(
            "SELECT seq FROM sqlite_sequence WHERE name='notices'"
        ).scalar() or 0
        connection.exec_driver_sql("ALTER TABLE notices RENAME TO legacy_notices")
        connection.exec_driver_sql("DROP INDEX IF EXISTS ix_notices_user_id")
        Notice.__table__.create(connection)
        columns = "id, installment_id, user_id, day, kind, text, mode, read, telegram_attempted"
        connection.exec_driver_sql(
            f"INSERT INTO notices ({columns}) SELECT {columns} FROM legacy_notices"
        )
        connection.exec_driver_sql(
            "UPDATE sqlite_sequence SET seq=max(seq, ?) WHERE name='notices'", (sequence,)
        )
        connection.exec_driver_sql("DROP TABLE legacy_notices")


def initialize(engine):
    with transaction(engine, write=True) as db:
        Base.metadata.create_all(db.connection())
        upgrade_schema(db.connection())
        clock = db.get(Clock, 1)
        if clock is None:
            clock = Clock(
                id=1, today=datetime.now(ZoneInfo("Asia/Yekaterinburg")).date()
            )
            db.add(clock)
        seed_calendars(db, clock.today)
        existing_names = set(db.scalars(select(Product.name)))
        if not existing_names:
            db.add_all(
                Product(
                    name=name,
                    category=CATEGORIES[category],
                    price=rubles * 100,
                    image=image,
                    detail=detail,
                )
                for name, category, rubles, image, detail in CATALOG
            )
        db.add_all(
            Product(
                name=card["name"],
                category=card["category"],
                price=card["rubles"] * 100,
                image=card["image"],
                detail=card["description"],
            )
            for card in COLLECTION
            if card["name"] not in existing_names
        )


def engine_from_env():
    return build_engine(getenv("PARTLY_DB_URL", "sqlite:///./partly.sqlite3"))
