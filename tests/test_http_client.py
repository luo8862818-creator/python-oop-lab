from utils.http_client import HttpClient


def test_token_management():

    client = HttpClient(
        "http://127.0.0.1:8080"
    )

    try:

        # 设置 Token
        client.set_token("test123456")

        assert (
            client.session.headers["Authorization"]
            == "Bearer test123456"
        )

        # 清除 Token
        client.clear_token()

        assert (
            "Authorization"
            not in client.session.headers
        )

    finally:

        client.close()