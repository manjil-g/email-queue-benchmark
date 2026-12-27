import psycopg
import pytest

from benchmark import DATABASE_URL
from queue_checks import set_up


@pytest.fixture
def conn():
    with psycopg.connect(DATABASE_URL) as connection:
        set_up(connection, total=50, due=5, body_kb=1)
        yield connection
