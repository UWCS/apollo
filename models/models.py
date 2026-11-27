import logging
from typing import Annotated

from sqlalchemy import BigInteger, ForeignKey, MetaData, create_engine
from sqlalchemy.orm import (
    DeclarativeBase,
    MappedAsDataclass,
    mapped_column,
    sessionmaker,
)

from config import CONFIG

# check connection pool
engine = create_engine(CONFIG.DATABASE_CONNECTION, pool_pre_ping=True)
if CONFIG.SQL_LOGGING:
    logging.basicConfig()
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
SessionLocal = sessionmaker(bind=engine)

# todo: move all cogs out from sharing a session. use local for future
db_session = SessionLocal()

# some useful re-usable column types
# dataclass args (init, default) cannot be part of annotations and must be explicit
IntPk = Annotated[int, mapped_column(primary_key=True)]
UserId = Annotated[int, mapped_column(ForeignKey("users.id"))]
# discord 'snowflakes' are the really long IDs that you get as like channel or user IDs
# this annotated column map type uses BigInteger to encode those and convert to python ints
DiscordSnowflake = Annotated[int, mapped_column(BigInteger)]


class Base(MappedAsDataclass, DeclarativeBase):
    """
    Base model for all of Apollo's Models
    Uses SQLAlchemy's declarative dataclass mapping API
    """

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
