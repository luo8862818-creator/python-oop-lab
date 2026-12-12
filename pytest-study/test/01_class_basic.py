class Device:
    def __init__(self,name, mac, rssi, battery):
        self.name = name
        self.mac = mac
        self.rssi = rssi
        self.battery = battery
    def show(self):
        print("设备名称：" + self.name + ", MAC：" + self.mac + ", rssi：" + str(self.rssi) + ", battery：" + str(self.battery))

device1 = Device("SC02", "48:52:00:00:00:01", -65, 90)
device2 = Device("SM02", "C4:D1:00:00:00:02", -82, 75)

device1.show()
device2.show()