"""Shared fixtures: one database connection per role, closed after each test."""

from collections.abc import Iterator

import psycopg
import pytest

from data_copilot import seed
from data_copilot.config import OWNER_ROLE, READER_ROLE, get_settings


@pytest.fixture(scope="session")
def olist_data() -> None:
    """Load the Olist data once per run when the database is empty.

    Tests that read business data use it, so they do not depend on running after
    test_seed.py. In CI the database starts empty, with only the migrations.
    """
    with psycopg.connect(**get_settings().connect_kwargs(OWNER_ROLE)) as conn:
        row = conn.execute("SELECT EXISTS (SELECT 1 FROM orders)").fetchone()
    if not (row and row[0]):
        seed.main()


@pytest.fixture
def owner() -> Iterator[psycopg.Connection]:
    with psycopg.connect(**get_settings().connect_kwargs(OWNER_ROLE), autocommit=True) as conn:
        yield conn


@pytest.fixture
def reader() -> Iterator[psycopg.Connection]:
    with psycopg.connect(**get_settings().connect_kwargs(READER_ROLE), autocommit=True) as conn:
        yield conn
