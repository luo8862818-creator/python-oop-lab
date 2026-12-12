def test_get_user(http_client):

    response = http_client.get("/users/1")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == 1


def test_get_post(http_client):

    response = http_client.get("/posts/1")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == 1


def test_create_post(http_client):

    response = http_client.post(
        "/posts",
        json={
            "title": "pytest",
            "body": "hello world",
            "userId": 1
        }
    )

    assert response.status_code == 201

    data = response.json()

    assert data["title"] == "pytest"


def test_patch(http_client):

    response = http_client.patch(
        "/posts/1",
        json={
            "title": "修改后的标题"
        }
    )

    assert response.status_code == 200