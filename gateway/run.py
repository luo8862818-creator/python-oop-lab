"""从项目根目录运行 python gateway/run.py，默认仅运行网关离线测试。"""
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (root / "src", root.parent, root.parent / "bedband/src",
                                 root / ".deps", root.parent / "bedband/.deps")]

from gateway.cli import main

if __name__ == "__main__":
    sys.exit(main())
