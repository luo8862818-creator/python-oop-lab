import yaml
import pytest

from pathlib import Path

from utils.variable import (
    extract_value,
    replace_variables
)


# ==========================================
# 1. 读取 YAML 测试流程
# ==========================================

def load_cases():

    path = (
        Path(__file__).resolve().parents[1]
        / "cases"
        / "login_cases.yaml"
    )

    with open(path, encoding="utf-8") as f:

        return yaml.safe_load(f)


FLOW = load_cases()

# 获取测试人员
PERSONS = FLOW["test_data"]["persons"]


# ==========================================
# 2. JSON 响应解析
# ==========================================

def get_response_json(response, step_name):

    try:

        data = response.json()

    except ValueError:

        pytest.fail(
            f"{step_name}响应不是合法JSON：\n"
            f"{response.text[:500]}"
        )

    assert isinstance(data, dict), (
        f"{step_name}响应格式错误，预期 JSON 对象"
    )

    return data


# ==========================================
# 3. 接口关联测试
# ==========================================

@pytest.mark.parametrize(
    "person",
    PERSONS,
    ids=[person["name"] for person in PERSONS]
)
def test_login_flow(http_client, person):

    # --------------------------------------
    # 3.1 初始化变量仓库
    # --------------------------------------

    variables = {
        "sn": person["sn"]
    }

    print("\n" + "=" * 50)
    print(f"当前测试人员：{person['name']}")
    print(f"当前 SN：{variables['sn']}")
    print("=" * 50)


    # --------------------------------------
    # 3.2 按照 YAML 顺序执行接口
    # --------------------------------------

    for step in FLOW["steps"]:

        print(f"\n开始执行：{step['name']}")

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

        # 发送 HTTP 请求
        response = http_client.request(
            method=step["method"],
            path=request_path,
            **kwargs
        )

        # ----------------------------------
        # 3.3 验证 HTTP 状态码
        # ----------------------------------

        assert response.status_code == step["expected_status"], (
            f"{step['name']}失败\n"
            f"预期状态码：{step['expected_status']}\n"
            f"实际状态码：{response.status_code}\n"
            f"响应内容：{response.text}"
        )

        print(f"{step['name']}执行成功")

        # ----------------------------------
        # 3.4 提取响应变量
        # ----------------------------------

        if "extract" in step:

            response_data = get_response_json(
                response,
                step["name"]
            )

            for name, json_path in step["extract"].items():

                value = extract_value(
                    response_data,
                    json_path
                )

                assert value is not None and value != "", (
                    f"提取变量为空：{name}"
                )

                # 保存变量
                variables[name] = value

                # 隐藏 Token
                if name.lower() in ("token", "access_token"):

                    print(f"提取变量：{name} = ******")

                else:

                    print(f"提取变量：{name} = {value}")


        # ==================================
        # 3.5 查询全部人员
        # ==================================

        if step["id"] == "person_list":

            data = get_response_json(
                response,
                step["name"]
            )

            # 验证业务状态码
            assert data.get("code") == 200, (
                f"查询人员失败：{data}"
            )

            # 验证数据类型
            records = data.get("data")

            assert isinstance(records, list), (
                "人员列表 data 应该是 list"
            )

            # 验证总人数
            expected_count = FLOW["test_data"][
                "expected_person_count"
            ]

            actual_count = data.get("count")

            assert actual_count == expected_count, (
                f"人员总数错误，"
                f"预期：{expected_count}，"
                f"实际：{actual_count}"
            )

            # 验证当前返回人数
            assert len(records) == expected_count, (
                f"当前返回人数错误，"
                f"预期：{expected_count}，"
                f"实际：{len(records)}"
            )

            # 验证返回的人员 SN
            expected_sns = {
                item["sn"] for item in PERSONS
            }

            actual_sns = {
                item.get("sn") for item in records
            }

            assert actual_sns == expected_sns, (
                f"人员 SN 不匹配\n"
                f"预期：{expected_sns}\n"
                f"实际：{actual_sns}"
            )

            print("\n全部人员查询验证通过")
            print(f"人员总数：{actual_count}")
            print(f"当前返回：{len(records)}")


        # ==================================
        # 3.6 根据 SN 查询人员
        # ==================================

        if step["id"] == "person_by_sn":

            data = get_response_json(
                response,
                step["name"]
            )

            # 验证业务状态码
            assert data.get("code") == 200, (
                f"SN 查询失败：{data}"
            )

            records = data.get("data")

            # 验证数据类型
            assert isinstance(records, list), (
                "SN 查询返回的 data 应该是 list"
            )

            # 验证只能查询到一个人
            assert len(records) == 1, (
                f"SN 查询结果数量错误，"
                f"预期：1，实际：{len(records)}"
            )

            # 获取查询结果
            person_data = records[0]

            # 验证 SN 是否一致
            assert person_data.get("sn") == variables["sn"], (
                f"SN 不匹配\n"
                f"请求 SN：{variables['sn']}\n"
                f"返回 SN：{person_data.get('sn')}"
            )

            print("\nSN 查询验证通过")
            print(f"请求 SN：{variables['sn']}")
            print(f"返回人数：{len(records)}")

    print("\n" + "=" * 50)
    print(f"{person['name']} 测试流程执行完成")
    print("=" * 50)