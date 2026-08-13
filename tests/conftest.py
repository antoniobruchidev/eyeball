import pytest

from eyeball import store


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "db.sqlite"


@pytest.fixture
def conn(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    yield c
    c.close()
