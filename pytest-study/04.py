import pytest


@pytest.fixture(autouse=True)
def prepare():
    print("测试前准备")

    yield

    print("测试后清理")


def test_a():
    print("测试A")


def test_b():
    print("测试B")