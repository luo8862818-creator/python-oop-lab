"""将本次 MQTT 业务结果合并到 pytest 已创建的 Allure 用例。"""
from pathlib import Path
from time import time

import allure_commons

from ..time_utils import run_id_for
from .allure_report import redact, save


class ReportBridge:
    def __init__(self, directory):
        self.directory = directory
        self.pending = None

    @allure_commons.hookimpl(tryfirst=True)
    def report_result(self, result):
        record, self.pending = self.pending, None
        if record:
            result.name = record.name
            result.steps.extend(record.steps)
            result.attachments.extend(record.attachments)
            keys = {label.name for label in record.labels}
            result.labels = [label for label in result.labels if label.name not in keys] + record.labels
            if ".实机." in record.fullName:
                result.fullName = record.fullName
                result.historyId, result.testCaseId = record.historyId, record.testCaseId
                # 不用业务通过覆盖 pytest 自身的异常（例如清理失败）。
                if result.status == "passed" or result.status == record.status or (
                        result.status == "failed" and record.status == "broken"):
                    result.status, result.statusDetails = record.status, record.statusDetails
                result.parameters.clear()
            else:
                result.description = record.statusDetails.message
        for parameter in result.parameters:
            parameter.value = redact({parameter.name: parameter.value})[parameter.name]
        if result.statusDetails:
            result.statusDetails.message = redact(result.statusDetails.message)
            result.statusDetails.trace = redact(result.statusDetails.trace)

    def close(self):
        allure_commons.plugin_manager.unregister(self)
        if self.pending:  # Ctrl+C 可能跳过 pytest 的 logfinish
            save(self.directory, self.pending)

    def pytest_terminal_summary(self, terminalreporter):
        terminalreporter.write_line(f'查看 Allure 报告  allure serve --host 127.0.0.1 "{self.directory}"')


def configure(config):
    if not config.option.allure_report_dir:
        path = config.rootpath / "reports" / "allure" / run_id_for(time()) / "allure-results"
        config.option.allure_report_dir = str(path)
    bridge = ReportBridge(Path(config.option.allure_report_dir).resolve())
    allure_commons.plugin_manager.register(bridge, "mqtt-reports")
    config.pluginmanager.register(bridge, "mqtt-reports")
    config.add_cleanup(bridge.close)
