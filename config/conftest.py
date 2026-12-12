import pytest

from utils.http_client import HttpClient
from config.settings import load_config


@pytest.fixture(scope="function")
def http_client():

    # 1. 读取配置
    config = load_config()

    # 2. 创建 HTTP 客户端
    print("初始化 HTTP 客户端")

    client = HttpClient(
        config["base_url"]
    )

    try:

        # 3. 将客户端交给测试函数
        yield client

    finally:

        # 4. 测试结束，关闭客户端
        print("关闭 HTTP 客户端")

        client.close()


@pytest.fixture(scope="function")
def auth_client(http_client):

    # 1. 登录
    response = http_client.post(
        "/login",
        json={
            "username": "admin",
            "password": "admin123"
        }
    )

    # 2. 验证登录成功
    assert response.status_code == 200, response.text

    # 3. 提取 Token
    data = response.json()

    token = data["token"]

    # 4. 设置 Token
    http_client.set_token(token)

    # 5. 返回已经登录的客户端
    return http_client