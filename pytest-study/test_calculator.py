import pytest
from calculator import add


# 参数化测试

@pytest.mark.parametrize("a, b, expected", [
    (2, 3, 5),
    (0, 0, 0),
    (-1, 1, 0),
    (-2, -3, -5)
], ids=[
    "正数相加",
    "零值相加",
    "正负数相加",
    "负数相加"
])
def test_add(a, b, expected):
    assert add(a, b) == expected


import pytest


def check_rssi(rssi, threshold):
    return rssi >= threshold


@pytest.mark.parametrize("rssi, threshold, expected", [
    (-60, -70, True),
    (-70, -70, True),
    (-71, -70, False),
    (-90, -70, False),
    (-30, -70, True)
])
def test_rssi(rssi, threshold, expected):
    actual = check_rssi(rssi, threshold)

    assert actual == expected

def jianfa(a, b):
    return a- b

@pytest.mark.parametrize("a,b, e",[
    (10,3, 7),
    (0,0, 0),
    (5,10, -5),
    (-5,-3, -2),
    (100,1, 98)
])
def test_jianfa(a,b,e):
    res = jianfa(a,b)
    assert res == e