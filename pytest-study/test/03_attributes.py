class Device:
    manufacturer = "VS"
    count = 0
    def __init__(self,name, mac,rssi,battery):
        self.name = name
        self.mac = mac
        self.rssi = rssi
        self.battery = battery
        Device.count += 1

    def show(self):
        print(f'厂商：{Device.manufacturer}, 设备 = {self.name}, MAC: {self.mac}, RSSI: {self.rssi}, 电量: {self.battery}')


d1 = Device("SC02", "48:52:00:00:00:01", -65, "90%")
# d2 = Device("SC02", "C4:D1:00:00:00:02", -65, "75%")
# d3 = Device("SC02", "48:52:00:00:00:03", -65, "85%")
d1.show()
d1.show()
# d3.show()

print(f'累计创建设备数量: {Device.count}')