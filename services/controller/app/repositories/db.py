import os
from contextlib import contextmanager

from sqlalchemy import create_engine

DATABASE_URL = os.environ["DATABASE_URL"]
connect_args = {}
if DATABASE_URL.startswith("postgresql+psycopg://"):
    connect_args["prepare_threshold"] = 0
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)


@contextmanager
def get_conn():
    with engine.begin() as conn:
        yield conn
