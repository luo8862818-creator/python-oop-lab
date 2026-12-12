def test_public_api(http_client):

    print("执行不需要登录的接口测试")

    assert http_client is not None


def test_private_api(auth_client):

    print("执行需要登录的接口测试")

    assert "Authorization" in auth_client.session.headers