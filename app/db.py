import ssl

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def async_database_url(value: str):
    """Accept standard provider URLs and select the asynchronous PostgreSQL driver."""
    url = make_url(value)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+asyncpg")
    return url


def database_connection_options(url):
    """Use the platform trust store when full TLS verification is requested."""
    if url.drivername == "postgresql+asyncpg" and url.query.get("ssl") == "verify-full":
        query = dict(url.query)
        query.pop("ssl")
        return url.set(query=query), {"ssl": ssl.create_default_context()}
    return url, {}


url, connect_args = database_connection_options(async_database_url(get_settings().database_url))
engine = create_async_engine(url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
