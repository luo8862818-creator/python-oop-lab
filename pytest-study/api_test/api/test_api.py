import requests


def test_get_user():
    url = "https://jsonplaceholder.typicode.com/users/1"

    response = requests.get(url, timeout=10)

    print(f'状态码：{response.status_code}')
    print(f'内容是：{response.json()}')

    assert response.status_code == 200
    assert response.json()["id"] == 2,(
        f'期望值：{2}，真实值：{response.json()["id"]}'
    )