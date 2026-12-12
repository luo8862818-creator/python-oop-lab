from validator import Validator


class TestCase:

    def __init__(self, name):
        self.name = name

    def run(self, data):
        raise NotImplementedError("子类必须实现run方法")


class BatteryTest(TestCase):

    def run(self, data):
        return Validator.check_battery(data["battery"])


class RssiTest(TestCase):

    def run(self, data):
        return Validator.check_rssi(data["rssi"])