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





# ==========================================
# JSON 嵌套路径获取
# ==========================================

def get_json_path(data, path):

    current = data

    # 按照 . 分割路径
    parts = path.split(".")

    for part in parts:

        # 当前是字典
        if isinstance(current, dict):

            if part not in current:
                raise AssertionError(
                    f"JSON 路径不存在：{path}，缺少字段：{part}"
                )

            current = current[part]

        # 当前是列表
        elif isinstance(current, list):

            try:
                index = int(part)
            except ValueError:
                raise AssertionError(
                    f"列表下标必须是数字：{part}"
                )

            if index < 0 or index >= len(current):
                raise AssertionError(
                    f"列表下标越界：{part}，当前长度：{len(current)}"
                )

            current = current[index]

        else:

            raise AssertionError(
                f"无法继续访问路径：{path}"
            )

    return current


# ==========================================
# JSON 嵌套字段值断言
# ==========================================

def assert_json_path_value(response, path, expected):

    actual = get_json_path(response.json(), path)

    assert actual == expected, (
        f"JSON 字段错误：{path}，"
        f"预期：{expected}，实际：{actual}"
    )


# ==========================================
# JSON 嵌套字段类型断言
# ==========================================

def assert_json_path_type(response, path, expected_type):

    actual = get_json_path(response.json(), path)

    assert isinstance(actual, expected_type), (
        f"JSON 字段类型错误：{path}，"
        f"预期：{expected_type.__name__}，"
        f"实际：{type(actual).__name__}"
    )