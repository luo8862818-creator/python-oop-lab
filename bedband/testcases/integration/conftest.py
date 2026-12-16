def pytest_addoption(parser):
    group = parser.getgroup("bedband")
    group.addoption("--live-broadcast", action="store_true",
                    help="立即连接真实网关，只监听和验证床带广播")
    group.addoption("--broadcast-seconds", type=int, metavar="N",
                    help="覆盖本次 --live-broadcast 的监听秒数")
    group.addoption("--live-sleep", action="store_true",
                    help="监听历史睡眠同步，默认只读，sleep_trigger=enter 时可按回车下发")
    group.addoption("--sleep-seconds", type=int, metavar="N", help="本次 --live-sleep 监听秒数")
    group.addoption("--sleep-mac", metavar="MAC", help="仅对配置内指定床带进行历史同步验收和可选下发")
