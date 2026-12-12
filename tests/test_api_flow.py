import yaml
import pytest

from pathlib import Path

from utils.variable import (
    extract_value,
    replace_variables
)


def load_cases():

    path = (
        Path(__file__).resolve().parents[1]
        / "cases"
        / "login_cases.yaml"
    )

    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


FLOW = load_cases()


def test_login_flow(http_client):

    # 保存接口之间传递的变量
    variables = {}

    # 按顺序执行 YAML 中的步骤
    for step in FLOW["steps"]:

        print(f"开始执行：{step['name']}")

        # 准备请求参数
        kwargs = {}

        for key in ("params", "headers", "json"):

            if key in step:

                kwargs[key] = replace_variables(
                    step[key],
                    variables
                )

        # 替换 URL 中的变量
        request_path = replace_variables(
            step["path"],
            variables
        )

        # 发送请求
        response = http_client.request(
            method=step["method"],
            path=request_path,
            **kwargs
        )

        # 验证状态码
        assert response.status_code == step["expected_status"], (
            f"{step['name']}失败，"
            f"状态码：{response.status_code}，"
            f"响应：{response.text}"
        )

        print(f"{step['name']}执行成功")

        # 提取响应变量
        if "extract" in step:

            response_data = response.json()

            for name, json_path in step["extract"].items():

                value = extract_value(
                    response_data,
                    json_path
                )

                assert value is not None, f"提取变量为空：{name}"

                variables[name] = value

                print(f"提取变量：{name} = {value}")