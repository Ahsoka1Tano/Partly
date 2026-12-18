from contextlib import contextmanager
from datetime import datetime
from os import getenv
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from .calendar import seed_calendars
from .catalog import CATALOG, CATEGORIES, COLLECTION
from .models import Base, Clock, Product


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


def initialize(engine):
    with transaction(engine, write=True) as db:
        Base.metadata.create_all(db.connection())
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
