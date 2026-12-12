from utils.assertions import (
    assert_status_code,
    assert_json_value,
    assert_json_type
)


def test_get_user(http_client):

    response = http_client.get("/users/1")

    assert_status_code(response, 200)

    assert_json_value(response, "id", 1)

    assert_json_type(response, "id", int)