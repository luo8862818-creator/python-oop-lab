class Device:
    def __init__(self, name, mac, bat, rssi):
        self.name = name
        self.mac = mac
        self._bat = bat
        self._rssi = rssi

    def set_battery(self, bat):
         self._bat = bat

    def get_battery(self):
        return self._bat

    def get_rssi(self):
        return self._rssi

    def set_rssi(self, rssi):
        self._rssi = rssi

d1 = Device("SC02", "48:52:00:00:00:01", 90, -65)

d1.set_battery(80)
print(d1.get_battery())

d1.set_battery(150)
print(d1.get_battery())

d1.set_rssi(-85)
print(d1.get_rssi())

d1.set_rssi(500)
print(d1.get_rssi())