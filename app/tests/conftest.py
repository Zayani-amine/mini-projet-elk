import os
import sys
from pathlib import Path

os.environ["ENABLE_STATUS_POLLER"] = "0"
os.environ["ENABLE_METRICS_REFRESHER"] = "0"

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from app.app import create_app


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    storage_root = tmp_path_factory.mktemp("app-storage")
    application = create_app()
    application.config.update(
        TESTING=True,
        STAGING_DIR=str(storage_root / "staging"),
        INBOX_DIR=str(storage_root / "inbox"),
    )
    yield application
    application.config["TESTING"] = False


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def storage(app, tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, "STAGING_DIR", str(tmp_path / "staging"))
    monkeypatch.setitem(app.config, "INBOX_DIR", str(tmp_path / "inbox"))
    return tmp_path
