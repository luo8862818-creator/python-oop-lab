import pytest


@pytest.fixture
def device():
    print("初始化设备")
    return {
        "name": "SC02",
        "bat": 90,
        "rssi": -65
    }

@pytest.fixture(scope="session")
def mqtt_client():
    print("连接MQTT")

    yield "模拟MQTT客户端"

    print("断开MQTT")



def test_send(mqtt_client):
    print("发送数据")


def test_receive(mqtt_client):
    print("接收数据")


def test_name(device):
    assert device["name"] == "SC02"


def test_bat(device):
    assert device["bat"] == 90


def test_rssi(device):
    assert device["rssi"] == -65