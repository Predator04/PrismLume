"""Test setup: a throwaway data folder, and no real network traffic to bulbs."""
import os
import sys
import tempfile

import pytest

DATA = tempfile.mkdtemp(prefix="prismlume-test-")
os.environ["PRISMLUME_DATA_DIR"] = DATA
os.environ.pop("PORT", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as A  # noqa: E402  (must come after the env var above)

SENT = []
A.lan_control = lambda ip, cmd, data: SENT.append((ip, cmd, data))   # never send UDP in tests
A.list_devices = lambda max_age=60: {"data": {"devices": []}}        # never call the Govee cloud
AUTOSTART = []
A._set_autostart = lambda enable: (AUTOSTART.append(bool(enable)),                  # never touch the registry
                                   {"autostart": bool(enable), "applied": True, "note": "test"})[1]

BULBS = {f"DEV{i:02d}": f"192.0.2.{i}" for i in range(1, 9)}           # TEST-NET addresses


@pytest.fixture(autouse=True)
def fresh_state():
    """Each test starts with 8 known bulbs, no PIN and nothing running."""
    A.LAN_MAP.clear()
    A.LAN_MAP.update(BULBS)
    A.PIN = ""
    A._pin_fails.clear()
    A.SETTINGS = {"port": None, "allowed_hosts": []}
    SENT.clear()
    yield
    A._party_stop.set()
    A._stop_effect()


@pytest.fixture
def client():
    return A.app.test_client()


@pytest.fixture
def app_module():
    return A


@pytest.fixture
def sent():
    return SENT


@pytest.fixture
def data_dir():
    return DATA
