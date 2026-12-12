import pytest


@pytest.fixture(scope="session")
def config():
    print("读取配置")
    return "配置数据"


@pytest.fixture(scope="session")
def client(config):
    print("建立连接")
    yield "客户端"
    print("断开连接")


def test_a(client):
    print("测试A")


def test_b(client):
    print("测试B")


def test_c():
    print("测试C")