from mqtt_client import MQTTClient
from test_case import BatteryTest, RssiTest
from test_runner import TestRunner


if __name__ == "__main__":

    client = MQTTClient("127.0.0.1", 1883)

    runner = TestRunner(client)

    runner.add_case(BatteryTest("电量合法性测试"))
    runner.add_case(RssiTest("RSSI合法性测试"))

    runner.run()