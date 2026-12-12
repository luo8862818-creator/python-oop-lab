import pytest


@pytest.fixture
def config():
    print("读取配置")
    return {
        "host": "127.0.0.1",
        "port": 1883
    }


@pytest.fixture
def mqtt_client(config):
    print(f"连接服务器：{config['host']}:{config['port']}")

    return "MQTT客户端"


def test_send(mqtt_client):
    print("发送数据")
    assert mqtt_client == "MQTT客户端"