import pytest


@pytest.fixture(scope="session")
def device():
    print("初始化设备")

    yield {
        "name": "SC02",
        "mac": "48:52:00:00:00:01",
        "bat": 90,
        "rssi": -65
    }

    print("释放设备")