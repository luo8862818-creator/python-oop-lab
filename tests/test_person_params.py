import pytest

from utils.assertions import assert_status_code


@pytest.mark.parametrize(
    "page, limit",
    [
        (1, 10),
        (1, 100),
        (2, 10),
        (1, 10000)
    ],
    ids=[
        "第一页_10条",
        "第一页_100条",
        "第二页_10条",
        "第一页_10000条"
    ]
)
def test_person_info_list(auth_client, page, limit):

    # 1. 发送请求
    response = auth_client.get(
        "/health/api/v1/person-info-list",
        params={
            "page": page,
            "limit": limit
        }
    )

    # 2. 检查 HTTP 状态码
    assert_status_code(response, 200)

    # 3. 获取 JSON
    data = response.json()

    # 4. 检查业务状态码
    assert data["code"] == 200

    # 5. 检查返回数据类型
    assert isinstance(data["data"], list)

    # 6. 检查总数类型
    assert isinstance(data["count"], int)

    # 7. 检查当前返回数量不超过分页限制
    assert len(data["data"]) <= limit

    # 8. 打印测试信息
    print(f"\n当前页码：{page}")
    print(f"每页数量：{limit}")
    print(f"返回人员：{len(data['data'])}")
    print(f"总人员数：{data['count']}")