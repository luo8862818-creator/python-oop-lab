import os
from pathlib import Path

import yaml


# 获取当前文件所在目录
CONFIG_FILE = Path(__file__).parent / "config.yaml"


def load_config():

    # 1. 读取 YAML 配置
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # 2. 获取环境变量
    env_name = os.getenv(
        "TEST_ENV",
        config["default_env"]
    )

    # 3. 获取所有环境配置
    environments = config["environments"]

    # 4. 判断环境是否存在
    if env_name not in environments:
        raise ValueError(f"没有配置这个环境：{env_name}")

    # 5. 获取当前环境配置
    current_config = environments[env_name]

    return {
        "env": env_name,
        **current_config
    }