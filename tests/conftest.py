import shutil
from pathlib import Path

import pytest

from agent.config import Config
from agent.db import store
from agent.db.connection import connect, migrate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path):
    """A throwaway copy of the config folder so tests never touch real data."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path


@pytest.fixture
def cfg(project):
    return Config(project)


@pytest.fixture
def conn(cfg):
    c = connect(":memory:")
    migrate(c)
    market = cfg.market("oahu")
    with c:
        store.ensure_market(c, market)
        for sid, src in cfg.sources.items():
            store.ensure_source(c, sid, src)
    return c
