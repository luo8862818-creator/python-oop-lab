import json

import pytest

@pytest.fixture
def config():
    from bedband.config_loader import EXAMPLE, load_config

    return load_config(EXAMPLE)


@pytest.fixture
def samples():
    from bedband.config_loader import ROOT

    return json.loads((ROOT / "fixtures/mqtt_samples/gateway_v16.json").read_text(encoding="utf8"))


def adv(mac, state=2, status=0x36):
    # 按 V1.0.5 字段表构造，非实机抓包。
    return f"0201060509534D303215FF5653010301{mac[-8:]}FC{status:02x}644{state:x}50481028785055"


def algorithm(state=2):
    return f"061c{state:02x}5048102855090304050402010203fd507800010012037001025c01"


def packet(c, seq=1, end=True, **changes):
    # 默认合成每包一条有效帧，首尾包另含标志。允许外层测试单独覆盖字段。
    data = ["e3051166200000"] if seq == 1 else []
    data.append(f"e320116b40{max(seq - 1, 0):04x}" + "00" * 27)
    if end:
        data.append(f"e305116c50{seq:04x}")
    p = dict(taskId="31ce59b7-11ae-4ddf-b72a-79f2271a4d48", usbmac=c["gateway"]["usbmac"],
             mac=c["devices"]["include"][0], connResult=1, pkgSeq=seq, isEnd=end,
             dataType="syncData", syncResult="complete" if end else "normal",
             syncDataCnt=len(data), syncData=data)
    return {**p, **changes}
