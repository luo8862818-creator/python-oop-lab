import pytest
import requests


@pytest.fixture(scope="session")
def http_session():

    print("创建 HTTP Session")

    client = requests.Session()

    client.headers.update({
        "Accept": "application/json"
    })

    yield client

    print("关闭 HTTP Session")

    client.close()


@pytest.fixture(scope="session")
def auth_session():

    client = requests.Session()

    # 1. 登录接口
    response = client.post(
        "http://127.0.0.1:8080/login",
        json={
            "username": "admin",
            "password": "123456"
        },
        timeout=10
    )

    # 2. 验证登录成功
    assert response.status_code == 200, response.text

    # 3. 获取 Token
    data = response.json()

    token = data["token"]

    # 4. 自动设置请求头
    client.headers.update({
        "Authorization": f"Bearer {token}"
    })

    print("登录成功，Token 已设置")

    yield client

    # 5. 测试结束关闭连接
    client.close()