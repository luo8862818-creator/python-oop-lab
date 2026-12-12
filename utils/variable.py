import re


# def extract_value(data, path):
#     """
#     从 JSON 数据中提取字段
#     支持：token
#     支持：data.token
#     """
#
#     result = data
#
#     for key in path.split("."):
#
#         if not isinstance(result, dict) or key not in result:
#             raise AssertionError(f"响应中找不到字段：{path}")
#
#         result = result[key]
#
#     return result

def extract_value(data, path):

    for key in path.split("."):

        if not isinstance(data, dict) or key not in data:
            raise AssertionError(f"响应中找不到字段：{path}")

        data = data[key]

    return data

def find_value(data, path):

    for key in path.split("."):

        if not isinstance(data, dict) or key not in data:
            return False, None

        data = data[key]

    return True, data


def replace_variables(data, variables):
    """
    替换 ${变量名}
    """

    if isinstance(data, dict):

        return {
            key: replace_variables(value, variables)
            for key, value in data.items()
        }

    if isinstance(data, list):

        return [
            replace_variables(item, variables)
            for item in data
        ]

    if isinstance(data, str):

        def replace(match):

            name = match.group(1)

            if name not in variables:
                raise AssertionError(f"变量不存在：{name}")

            return str(variables[name])

        return re.sub(r"\$\{(\w+)\}", replace, data)

    return data