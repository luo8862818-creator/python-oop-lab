import logging

import pytest

logger = logging.getLogger(__name__)


def test_add():
    a = 10
    b = 3
    expected = 13

    logger.debug(f"输入参数：a={a}, b={b}")

    result = a + b

    result = 12

    logger.debug(f"实际结果：{result}")
    logger.debug(f"预期结果：{expected}")

    assert result == expected,(
        f"计算错误，预期：{expected}，实际：{result}"
    )




@pytest.mark.parametrize("a,b,expected", [
    (10, 3, 7),
    (20, 5, 15),
    (100, 1, 98)
])
def test_jianfa(a, b, expected):
    logger.info(f"开始测试：{a} - {b}")

    result = a - b

    logger.info(f"实际结果：{result}")
    logger.info(f"预期结果：{expected}")

    assert result == expected, (
        f"减法计算错误，预期：{expected}，实际：{result}"
    )