"""SQLite connection and SQLAlchemy session setup."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def initialize_database() -> None:
    # Import models here so metadata includes all mapped tables before creation.
    from app.models import workflow, workflow_execution, teaching  # noqa: F401

    Base.metadata.create_all(bind=engine)


def check_database() -> None:
    with engine.connect() as connection:
        connection.exec_driver_sql("SELECT 1")


def get_db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
