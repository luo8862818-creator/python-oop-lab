class Scanner:

    def scan(self):
        print("扫描蓝牙广播")
        return "A618AFA8"


class Parser:

    def parse(self, data):
        print(f"解析广播数据: {data}")

        return {
            "name": "SC02",
            "battery": 90
        }


class MQTTClient:

    def publish(self, data):
        print(f"发送MQTT数据: {data}")


class Gateway:

    def __init__(self):
        self.scanner = Scanner()
        self.parser = Parser()
        self.mqtt = MQTTClient()

    def run(self):
        raw_data = self.scanner.scan()
        parsed_data = self.parser.parse(raw_data)
        self.mqtt.publish(parsed_data)


gateway = Gateway()
gateway.run()