import pytest

from bedband.protocol.mac_utils import target_mac, normalize_mac


def test_filter(config):
    d = config["devices"]
    assert len(d["include"]) == 4
    for mac in d["include"]:
        for sep in ("", ":", "-"):
            assert target_mac(sep.join(bytes.fromhex(mac).hex(" ").split()), d) == mac
    assert d["exclude"][0].endswith("007D")
    for other in d["exclude"] + ["AAAAAAAAAAAA"]:
        assert target_mac(other, d) is None


@pytest.mark.parametrize("bad", ["abc", None, "abcdefgh1234", 42])
def test_invalid(bad):
    with pytest.raises(ValueError):
        normalize_mac(bad)
