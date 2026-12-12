def assert_value(actual, operator, expected=None):

    if operator == "==":

        assert actual == expected, f"预期等于 {expected}，实际为 {actual}"

    elif operator == "!=":

        assert actual != expected, f"预期不等于 {expected}，实际为 {actual}"

    elif operator == ">":

        assert actual > expected, f"预期大于 {expected}，实际为 {actual}"

    elif operator == "<":

        assert actual < expected, f"预期小于 {expected}，实际为 {actual}"

    elif operator == "contains":

        assert expected in actual, f"{actual} 不包含 {expected}"

    elif operator == "not_empty":

        assert actual is not None and actual != "" and actual != [] and actual != {}, \
            "实际数据为空"

    elif operator == "length":

        assert isinstance(actual, list), "实际数据不是列表"

        assert len(actual) == expected, \
            f"预期长度为 {expected}，实际长度为 {len(actual)}"

    else:

        raise ValueError(f"不支持的断言操作符：{operator}")