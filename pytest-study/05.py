import pytest


@pytest.fixture(scope="session", autouse=True)
def environment():
    print("初始化环境")
    yield
    print("清理环境")


@pytest.fixture
def client():
    print("建立连接")
    yield "MQTT客户端"
    print("断开连接")


def test_a(client):
    print("测试A")


def test_b():
    print("测试B")


def test_c(client):
    print("测试C")