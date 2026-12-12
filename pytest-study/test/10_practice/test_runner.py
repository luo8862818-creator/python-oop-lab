class TestRunner:

    def __init__(self, client):
        self.client = client
        self.cases = []

    def add_case(self, case):
        self.cases.append(case)

    def run(self):
        self.client.connect()

        data = self.client.receive()

        print(f"收到数据：{data}")

        passed = 0
        failed = 0

        for case in self.cases:

            result = case.run(data)

            if result:
                passed += 1
                print(f"[PASS] {case.name}")
            else:
                failed += 1
                print(f"[FAIL] {case.name}")

        print("\n========== 测试结果 ==========")
        print(f"测试总数：{len(self.cases)}")
        print(f"通过数量：{passed}")
        print(f"失败数量：{failed}")