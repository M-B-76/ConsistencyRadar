"""Database configuration for local development and production deployments."""

import os
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Base class for persistence models."""


def database_url() -> str:
    return os.getenv("DATABASE_URL", "sqlite:///./consistency_radar.db")


def create_session_factory(url: str | None = None) -> sessionmaker[Session]:
    configured_url = url or database_url()
    connect_args = {"check_same_thread": False} if configured_url.startswith("sqlite") else {}
    engine = create_engine(configured_url, connect_args=connect_args)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def initialize_database(session_factory: sessionmaker[Session]) -> None:
    from app.models.entities import Claim, Chunk, Document, Finding, Project, Source  # noqa: F401

    Base.metadata.create_all(session_factory.kw["bind"])


def get_session(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    with session_factory() as session:
        yield session
