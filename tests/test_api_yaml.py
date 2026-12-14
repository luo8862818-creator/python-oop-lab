import yaml
import pytest
from utils.assertions import assert_value
from utils.variable import extract_value
from pathlib import Path
from utils.variable import find_value


def load_cases():

    file_path = (
        Path(__file__).resolve().parents[1]
        / "cases"
        / "api_cases.yaml"
    )

    with open(file_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


CASES = load_cases()


@pytest.mark.parametrize(
    "case",
    CASES,
    ids=lambda case: case["id"]
)
def test_api(http_client, case):

    print(f"开始测试：{case['name']}")

    # 1. 准备请求参数
    request_kwargs = {}

    for key in ("params", "headers", "json"):

        if key in case:
            request_kwargs[key] = case[key]

    # 2. 发送 HTTP 请求
    response = http_client.request(
        method=case["method"],
        path=case["path"],
        **request_kwargs
    )

    # 3. 验证状态码
    assert response.status_code == case["expected_status"]

    # 获取响应数据
    data = response.json()

    # 遍历 YAML 中的断言
    for assertion in case.get("assertions", []):

        field = assertion["field"]
        operator = assertion["operator"]

        # 判断字段是否存在
        if operator in ("exists", "not_exists"):

            exists, actual = find_value(data, field)

            if operator == "exists":
                assert exists, f"字段不存在：{field}"

            elif operator == "not_exists":
                assert not exists, f"字段不应该存在：{field}"

            continue

        # 其他断言
        actual = extract_value(data, field)

        expected = assertion.get("expected")

        assert_value(
            actual,
            operator,
            expected
        )