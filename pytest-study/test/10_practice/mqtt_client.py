class MQTTClient:

    def __init__(self, host, port):
        self.host = host
        self.port = port

    def connect(self):
        print(f"连接服务器：{self.host}:{self.port}")

    def receive(self):
        return {
            "name": "SC02",
            "mac": "48:52:00:00:00:01",
            "battery": 90,
            "rssi": -65
        }