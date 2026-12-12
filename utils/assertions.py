# ==========================================
# 通用数据断言
# ==========================================

def assert_value(actual, operator, expected=None):

    if operator == "==":

        assert actual == expected, (
            f"预期等于 {expected}，实际为 {actual}"
        )

    elif operator == "!=":

        assert actual != expected, (
            f"预期不等于 {expected}，实际为 {actual}"
        )

    elif operator == ">":

        assert actual > expected, (
            f"预期大于 {expected}，实际为 {actual}"
        )

    elif operator == "<":

        assert actual < expected, (
            f"预期小于 {expected}，实际为 {actual}"
        )

    elif operator == "contains":

        assert expected in actual, (
            f"{actual} 不包含 {expected}"
        )

    elif operator == "not_empty":

        assert actual is not None and actual != "" \
            and actual != [] and actual != {}, (
                "实际数据为空"
            )

    elif operator == "length":

        assert isinstance(actual, list), (
            "实际数据不是列表"
        )

        assert len(actual) == expected, (
            f"预期长度为 {expected}，实际长度为 {len(actual)}"
        )

    else:

        raise ValueError(f"不支持的断言操作符：{operator}")


# ==========================================
# HTTP 状态码断言
# ==========================================

def assert_status_code(response, expected):

    actual = response.status_code

    assert actual == expected, (
        f"HTTP 状态码错误，"
        f"预期：{expected}，实际：{actual}"
    )


# ==========================================
# 获取 JSON 字段
# ==========================================

def get_json_field(response, field):

    try:

        data = response.json()

    except ValueError as exc:

        raise AssertionError(
            "响应内容不是合法的 JSON"
        ) from exc

    if not isinstance(data, dict):

        raise AssertionError(
            "JSON 响应顶层不是对象"
        )

    if field not in data:

        raise AssertionError(
            f"JSON 中不存在字段：{field}"
        )

    return data[field]


# ==========================================
# JSON 字段值断言
# ==========================================

def assert_json_value(response, field, expected):

    actual = get_json_field(response, field)

    assert_value(actual, "==", expected)


# ==========================================
# JSON 字段类型断言
# ==========================================

def assert_json_type(response, field, expected_type):

    actual = get_json_field(response, field)

    assert isinstance(actual, expected_type), (
        f"字段 {field} 类型错误，"
        f"预期：{expected_type.__name__}，"
        f"实际：{type(actual).__name__}"
    )


# ==========================================
# JSON 列表长度断言
# ==========================================

def assert_json_length(response, field, expected):

    actual = get_json_field(response, field)

    assert_value(actual, "length", expected)