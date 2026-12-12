from utils.assertions import (
    assert_status_code,
    assert_json_path_value,
    assert_json_path_type,
    get_json_path
)


def test_person_info_list(auth_client):

    # =================================
    # 1. 请求人员列表
    # =================================

    response = auth_client.get(
        "/health/api/v1/person-info-list",
        params={
            "page": 1,
            "limit": 10000
        }
    )

    # =================================
    # 2. 基础断言
    # =================================

    assert_status_code(response, 200)

    assert_json_path_value(
        response,
        "code",
        200
    )

    assert_json_path_value(
        response,
        "msg",
        "操作成功"
    )

    # =================================
    # 3. 获取人员列表
    # =================================

    assert_json_path_type(
        response,
        "data",
        list
    )

    data = response.json()

    persons = get_json_path(
        data,
        "data"
    )

    # =================================
    # 4. 遍历人员
    # =================================

    for person_index, person in enumerate(persons):

        assert isinstance(person, dict)

        person_id = get_json_path(
            data,
            f"data.{person_index}.id"
        )

        person_name = get_json_path(
            data,
            f"data.{person_index}.name"
        )

        print(f"\n人员ID：{person_id}")
        print(f"人员名称：{person_name}")

        # 检查设备列表类型
        assert_json_path_type(
            response,
            f"data.{person_index}.deviceList",
            list
        )

        devices = person["deviceList"]

        # =================================
        # 5. 遍历设备
        # =================================

        for device_index, device in enumerate(devices):

            mac = get_json_path(
                data,
                f"data.{person_index}.deviceList.{device_index}.mac"
            )

            device_type = device["type"]

            assert isinstance(mac, str) and mac.strip()

            assert isinstance(device_type, str) and device_type.strip()

            print(f"    设备MAC：{mac}")
            print(f"    设备类型：{device_type}")

    # =================================
    # 6. 检查总数类型
    # =================================

    assert_json_path_type(
        response,
        "count",
        int
    )

    print(f"\n人员总数：{data['count']}")

    print("\n人员列表嵌套数据测试完成")