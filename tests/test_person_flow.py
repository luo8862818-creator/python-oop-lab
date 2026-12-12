import yaml

from pathlib import Path

from utils.variable import (
    extract_value,
    replace_variables
)


def load_flow():

    path = (
        Path(__file__).resolve().parents[1]
        / "cases"
        / "person_flow.yaml"
    )

    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


FLOW = load_flow()


def test_person_flow(http_client):

    # 创建变量仓库
    variables = {}

    # 按顺序执行 YAML
    for step in FLOW["steps"]:

        print(f"开始执行：{step['name']}")

        # 替换 URL 中的变量
        url = replace_variables(
            step["url"],
            variables
        )

        # 准备请求参数
        kwargs = {}

        if "json" in step:
            kwargs["json"] = replace_variables(
                step["json"],
                variables
            )

        # 发送请求
        response = http_client.request(
            method=step["method"],
            url=url,
            **kwargs
        )

        # 验证状态码
        assert response.status_code == step["expected_status"], response.text

        # 提取响应变量
        if "extract" in step:

            data = response.json()

            for name, json_path in step["extract"].items():

                value = extract_value(data, json_path)

                variables[name] = value

                print(f"提取变量：{name} = {value}")

        print(f"执行完成：{step['name']}")