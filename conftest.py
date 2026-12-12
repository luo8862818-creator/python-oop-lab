import pytest

from utils.http_client import HttpClient


@pytest.fixture(scope="session")
def http_client():

    print("初始化 HTTP 客户端")

    client = HttpClient(
        "https://jsonplaceholder.typicode.com"
    )

    yield client

    print("关闭 HTTP 客户端")

    client.close()