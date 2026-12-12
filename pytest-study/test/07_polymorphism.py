class SC02:

    def parse(self, data):
        print(f"按照SC02协议解析：{data}")


class SM02:

    def parse(self, data):
        print(f"按照SM02协议解析：{data}")


parsers = {
    "SC02": SC02(),
    "SM02": SM02()
}


def process_data(device_type, data):
    parser = parsers[device_type]
    parser.parse(data)


process_data("SC02", "A618AFA8")
process_data("SM02", "C4D1018A")