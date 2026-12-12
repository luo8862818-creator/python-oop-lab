class Device:
    count = 0

    def __init__(self, name, mac, rssi, bat):
        self.name = name
        self.mac = mac
        self.rssi = rssi
        self.bat = bat
        Device.count += 1

    def update_battery(self, bat):
        self.bat = bat

    def show(self):
        print(f"设备: {self.name}, MAC: {self.mac}, RSSI: {self.rssi}, 电量: {self.bat}%")

    def update_rssi(self, rssi):
        self.rssi = rssi
        return self.rssi


    @classmethod
    def get_count(cls):
        return cls.count

    @staticmethod
    def check_rssi(rssi):
        return -100 <= rssi <= 0


d1 = Device("SC02", "48:52:00:00:00:01", -65, 90)
d2 = Device("SM02", "C4:D1:00:00:00:02", -82, 75)

d1.update_battery(80)

d1.show()
d2.show()

d1.update_rssi(-95)
print(d1.rssi)

print(Device.get_count())

print(Device.check_rssi(-65))
print(Device.check_rssi(-150))
