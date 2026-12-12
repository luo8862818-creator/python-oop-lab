import pytest

from utils.assertions import (
    assert_value,
    assert_status_code,
    assert_json_value,
    assert_json_type,
    assert_json_length
)


# 模拟 HTTP 响应，不需要连接服务器
class FakeResponse:

    def __init__(self, status_code, data):

        self.status_code = status_code
        self.data = data

    def json(self):

        return self.data


@pytest.fixture
def response():

    return FakeResponse(
        200,
        {
            "code": 200,
            "message": "success",
            "age": 25,
            "data": [
                {"id": 1},
                {"id": 2}
            ]
        }
    )


# 测试状态码
def test_status_code(response):

    assert_status_code(response, 300)


# 测试 JSON 字段值
def test_json_value(response):

    assert_json_value(response, "code", 200)

    assert_json_value(response, "message", "success")


# 测试 JSON 字段类型
def test_json_type(response):

    assert_json_type(response, "age", int)

    assert_json_type(response, "message", str)


# 测试列表长度
def test_json_length(response):

    assert_json_length(response, "data", 2)


# 测试错误情况
def test_assert_fail(response):

    with pytest.raises(AssertionError):

        assert_json_value(response, "code", 500)


# 测试原来的通用断言
def test_common_assertion():

    assert_value(10, "==", 10)

    assert_value("SC02", "contains", "SC02")

    assert_value([1, 2, 3], "length", 3)