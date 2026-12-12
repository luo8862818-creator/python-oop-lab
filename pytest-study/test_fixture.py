import pytest


# @pytest.fixture(scope="package")
# def connection():
#     print("建立连接")
#     yield "MQTT客户端"
#     print("关闭连接")
#
#
# @pytest.mark.parametrize("a,b,expected", [
#     (10, 3, 7),
#     (5, 2, 3),
#     (100, 1, 99)
# ])
# def test_jianfa(connection, a, b, expected):
#     print(f"当前连接：{connection}")
#     assert a - b == expected


@pytest.fixture(scope="fun")
def device():
    print("初始化设备")
    data = {"name": "SC02", "bat": 90}
    yield data
    print("释放设备")


def test_name(device):
    assert device["name"] == "SC02"




def test_bat(device):
    assert device["bat"] == 90