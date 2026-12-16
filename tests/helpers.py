from __future__ import annotations

import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from fileflow.runner import Runner

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


def read_expected(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def table(result: dict, name: str) -> list[dict]:
    t = next(t for t in result["tables"] if t["name"] == name)
    return [dict(zip(t["header"], r)) for r in t["rows"]]


class TempCase(unittest.TestCase):
    """一時ディレクトリに履歴と作業用コピーを置くテスト基底クラス。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fileflow-test-"))
        self.runner = Runner(self.tmp / "home")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def copy_sample(self, rel: str) -> Path:
        dst = self.tmp / "work" / rel
        shutil.copytree(SAMPLES / rel, dst)
        return dst
