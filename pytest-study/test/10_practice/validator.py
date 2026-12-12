class Validator:

    @staticmethod
    def check_battery(battery):
        return 0 <= battery <= 100

    @staticmethod
    def check_rssi(rssi):
        return -100 <= rssi <= 0