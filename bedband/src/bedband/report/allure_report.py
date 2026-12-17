"""网关与床带共用的 Allure 数据模型，独立执行时不需要启动 pytest。"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from time import time
from uuid import uuid4

from allure_commons.logger import AllureFileLogger
from allure_commons.model2 import Attachment, Label, StatusDetails, TestResult, TestStepResult

STATUS = {"PASS": "passed", "FAIL": "failed", "TIMEOUT": "failed", "ERROR": "broken",
          "BLOCKED": "skipped", "UNVERIFIED": "skipped", "DISABLED": "skipped",
          "RECEIVED": "passed", "WAITING": "skipped"}
_PRIVATE = re.compile(r"password|passwd|pwd|secret|token|username|authorization|api[_-]?key|cookie|userid", re.I)
_URL = re.compile(r"(?i)\b(?:https?|mqtts?)://[^\s'\"<>]+")
_SECRETS = re.compile(r"(?i)\b(password|passwd|pwd|secret|token|username|authorization|api[_-]?key)"
                      r"(\s*[:=]\s*)(?:Bearer\s+)?[^\s,;]+")


def redact(value):
    if isinstance(value, dict):
        return {k: "***" if _PRIVATE.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        def clean_url(match):
            url = re.sub(r"(?<=://)[^/\s]*@", "***@", match.group())
            return re.sub(r"[?#].*", "?***", url)
        return _SECRETS.sub(r"\1\2***", _URL.sub(clean_url, value))
    return value


def ms(seconds):
    return None if seconds is None else round(seconds * 1000)


def make_result(module, feature, case_id, name, status, reason="", *, start=None, stop=None, live=True):
    mode = "实机" if live else "离线"
    full = f"{module}.{mode}.{case_id}"
    identity = hashlib.sha256(full.encode()).hexdigest()
    labels = {"parentSuite": module, "suite": feature, "subSuite": mode, "epic": module,
              "feature": feature, "story": case_id, "tag": status}
    end = time() if stop is None else stop
    return TestResult(uuid=str(uuid4()), fullName=full, historyId=identity, testCaseId=identity,
                      name=redact(f"{case_id} · {name}"), stage="finished",
                      labels=[Label(name=k, value=str(v)) for k, v in labels.items()],
                      status=STATUS.get(status, "broken"),
                      statusDetails=StatusDetails(message=redact(f"{status} {reason}".strip())),
                      start=ms(start if start is not None else end), stop=ms(end))


def step(parent, title, status="PASS", reason="", *, start=None, stop=None):
    item = TestStepResult(name=redact(str(title)), status=STATUS.get(status, "broken"),
                          start=ms(start), stop=ms(stop), stage="finished")
    if reason:
        item.statusDetails = StatusDetails(message=redact(str(reason)))
    parent.steps.append(item)
    return item


def attach(directory, parent, title, data):
    text = isinstance(data, str)
    source = f"{uuid4()}-attachment." + ("txt" if text else "json")
    content = redact(data)
    if not text:
        content = json.dumps(content, ensure_ascii=False, indent=2)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / source).write_text(content, encoding="utf8")
    parent.attachments.append(Attachment(name=title, source=source,
                                         type="text/plain" if text else "application/json"))


# 每个 pytest 进程有独立插件；临时目录中的报告单元用例仍可独立导出。
def destination(default, root):
    from allure_commons import plugin_manager
    bridge = plugin_manager.get_plugin("mqtt-reports")
    if bridge is not None and default.resolve().is_relative_to((root / "reports").resolve()):
        return bridge.directory, bridge
    return default, None


def save(directory, result, bridge=None):
    if bridge is None:
        AllureFileLogger(directory).report_result(result)
    else:
        bridge.pending = result
    return directory


def serve(directory):
    directory = Path(directory).resolve()
    if not any(directory.glob("*-result.json")):
        print(f"未找到 Allure 测试结果 {directory}")
        return False
    local = Path(__file__).resolve().parents[4] / "gateway/.deps/tools/node_modules/.bin/allure.cmd"
    cli = str(local) if local.is_file() else shutil.which("allure")
    if not cli:
        print("请在仓库根目录运行 npm.cmd install --prefix gateway/.deps/tools --ignore-scripts allure-commandline@2")
        return False
    print("正在打开本地 Allure 报告，按 Ctrl+C 停止查看。")
    try:
        code = subprocess.run([cli, "serve", "--host", "127.0.0.1", str(directory)], check=False).returncode
    except KeyboardInterrupt:
        return True
    except OSError as exc:
        print(f"无法启动 Allure，{exc}")
        return False
    if code:
        print(f"Allure 启动失败，请检查 Java 和 Allure 2 CLI。结果目录 {directory}")
    return code == 0
