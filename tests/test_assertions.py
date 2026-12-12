from utils.assertions import assert_value


def test_device():

    # 包含判断
    assert_value("SC02设备", "contains", "SC02")

    # 非空判断
    assert_value("abc123", "not_empty")

    # 列表长度
    assert_value([1, 2, 3], "length", 3)