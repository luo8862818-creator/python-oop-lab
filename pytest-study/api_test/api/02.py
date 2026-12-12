import pytest
import requests


@pytest.fixture(scope="session")
def base_url():
    return "https://jsonplaceholder.typicode.com"


def test_get_user(base_url):
    response = requests.get(
        f"{base_url}/users/1",
        timeout=10
    )

    assert response.status_code == 200
    assert response.json()["id"] == 1


def test_get_post(base_url):
    response = requests.get(
        f"{base_url}/posts/1",
        timeout=10
    )

    assert response.status_code == 200
    assert response.json()["id"] == 1



@pytest.mark.parametrize("user_id", [1, 2, 3, 4, 5])
def test_get_users(base_url, user_id):

    response = requests.get(
        f"{base_url}/users/{user_id}",
        timeout=10
    )

    assert response.status_code == 200
    assert response.json()["id"] == user_id