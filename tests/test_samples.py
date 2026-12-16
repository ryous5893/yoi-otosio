"""共有サンプルをアプリで処理し、生成側の正解（expected.csv）と照合する。"""
from __future__ import annotations

import os
import unittest

from tests.helpers import SAMPLES, TempCase, read_expected, table


class SampleTest(TempCase):
    def preview_and_check_rename(self, task: str):
        work = self.copy_sample(f"{task}/input")
        r = self.runner.execute(task, {"source": str(work)}, "preview")
        rows = {row["元のファイル名"]: row for row in table(r, "改名プレビュー")}
        expected = read_expected(SAMPLES / task / "expected.csv")
        self.assertEqual(len(expected), len(rows))
        for e in expected:
            got = rows[e["元のファイル名"]]
            self.assertEqual(e["期待結果"], got["結果"], e["元のファイル名"])
            if e["期待する新しい名前"]:
                self.assertEqual(e["期待する新しい名前"].replace("/", os.sep), got["新しい名前（出力先からの相対パス）"])
        return work, r

    def test_b08(self):
        work, r = self.preview_and_check_rename("B08")
        done = self.runner.execute("B08", {"source": str(work)}, "run", fingerprint=r["fingerprint"])
        self.assertEqual(0, done["summary"]["欠落"])
        expected = read_expected(SAMPLES / "B08" / "expected.csv")
        names = set(os.listdir(work))
        for e in expected:
            if e["期待結果"] in ("改名予定", "変更なし"):
                self.assertIn(e["期待する新しい名前"], names)
            else:
                self.assertIn(e["元のファイル名"], names)  # 衝突・対象外は元の名前のまま残る
        self.assertEqual(30, len(names))

    def test_b56(self):
        work, r = self.preview_and_check_rename("B56")
        done = self.runner.execute("B56", {"source": str(work)}, "run", fingerprint=r["fingerprint"])
        self.assertEqual("review", done["status"])
        self.assertEqual(12, done["summary"]["完了"])
        # 既存の仕分け済みファイルは上書きされていない
        existing = work / "佐川急便" / "20261209_佐川急便_123456789015.pdf"
        self.assertIn("既存の仕分け済み伝票", existing.read_text(encoding="utf-8"))

    def test_b15(self):
        r = self.runner.execute("B15", {"projects": str(SAMPLES / "B15/projects.csv"),
                                        "submitted": str(SAMPLES / "B15/submitted.csv")}, "run")
        got = {row["案件ID"]: row for row in table(r, "不足チェック結果")}
        expected = read_expected(SAMPLES / "B15/expected.csv")
        self.assertEqual(50, len(expected))
        for e in expected:
            self.assertEqual(e["期待判定"], got[e["案件ID"]]["判定"], e["案件ID"])
            if e["期待判定"] == "不足":
                self.assertEqual(e["期待する不足素材"], got[e["案件ID"]]["不足素材"], e["案件ID"])
        self.assertEqual(1, r["summary"]["案件一覧にない提出"])
        self.assertTrue(any(i["status"] == "案件ID重複" for i in r["items"]))

    def test_b17(self):
        r = self.runner.execute("B17", {"ledger": str(SAMPLES / "B17/ledger.csv")}, "run")
        got = {row["文書ID"]: row for row in table(r, "最新版一覧")}
        for e in read_expected(SAMPLES / "B17/expected.csv"):
            self.assertEqual(e["期待判定"], got[e["文書ID"]]["判定"], e["文書ID"])
            self.assertEqual(e["期待する採用ファイル"], got[e["文書ID"]]["採用ファイル"], e["文書ID"])

    def test_b30(self):
        r = self.runner.execute("B30", {"shipments": str(SAMPLES / "B30/shipments.csv"),
                                        "slips": str(SAMPLES / "B30/slips")}, "run")
        got = {row["出荷番号"]: row for row in table(r, "添付検査結果")}
        expected = read_expected(SAMPLES / "B30/expected.csv")
        self.assertEqual(50, len(expected))
        for e in expected:
            self.assertEqual(e["期待判定"], got[e["出荷番号"]]["判定"], e["出荷番号"])
        files = {row["ファイル名"]: row for row in table(r, "伝票ファイル照合")}
        for e in read_expected(SAMPLES / "B30/expected_files.csv"):
            self.assertEqual(e["期待状態"], files[e["ファイル名"]]["状態"])

    def test_b51(self):
        r = self.runner.execute("B51", {"mail_dir": str(SAMPLES / "B51/mails")}, "run")
        by_file = {i["source"]: i for i in r["items"]}
        ledger = table(r, "注文受付台帳")
        expected = read_expected(SAMPLES / "B51/expected.csv")
        self.assertEqual(20, len(expected))
        for e in expected:
            self.assertEqual(e["期待状態"], by_file[e["メールファイル"]]["status"], e["メールファイル"])
            if e["注文番号"]:
                self.assertEqual(e["注文番号"], by_file[e["メールファイル"]]["target"])
            n = sum(1 for row in ledger if row["メールファイル"] == e["メールファイル"])
            self.assertEqual(int(e["台帳の明細行数"]), n, e["メールファイル"])
        # 重複した注文番号は台帳に1回だけ
        orders = [row["注文番号"] for row in table(r, "注文一覧")]
        self.assertEqual(len(orders), len(set(orders)))

    def test_b55(self):
        r = self.runner.execute("B55", {"log": str(SAMPLES / "B55/inspection.log")}, "run")
        got = {row["不良コード"]: row["件数"] for row in table(r, "不良集計_種別別")}
        for e in read_expected(SAMPLES / "B55/expected.csv"):
            self.assertEqual(int(e["期待件数"]), got[e["不良コード"]], e["不良コード"])
        invalid = {row["行番号"]: row["理由"] for row in table(r, "不正ログ行")}
        exp_invalid = read_expected(SAMPLES / "B55/expected_invalid.csv")
        self.assertEqual(len(exp_invalid), len(invalid))
        for e in exp_invalid:
            self.assertIn(e["理由に含まれる語"], invalid[int(e["行番号"])])
        self.assertEqual(80, r["summary"]["ログ行数"])

    def test_b59(self):
        r = self.runner.execute("B59", {"terminals": str(SAMPLES / "B59/terminals.csv"),
                                        "monitor": str(SAMPLES / "B59/monitor.csv")}, "run")
        got = {(row["端末ID"], row["ドライブ"]): row["判定"] for row in table(r, "空き容量一覧")}
        missing = {row["端末ID"] for row in table(r, "未取得端末")}
        for e in read_expected(SAMPLES / "B59/expected.csv"):
            if e["期待判定"] == "未取得":
                self.assertIn(e["端末ID"], missing)
            else:
                self.assertEqual(e["期待判定"], got[(e["端末ID"], e["ドライブ"])], (e["端末ID"], e["ドライブ"]))
        self.assertEqual(1, r["summary"]["未登録端末"])

    def test_b60(self):
        r = self.runner.execute("B60", {"targets": str(SAMPLES / "B60/targets.csv"),
                                        "log": str(SAMPLES / "B60/backup.log")}, "run")
        got = {row["対象ID"]: row["判定"] for row in table(r, "最終成功日一覧")}
        for e in read_expected(SAMPLES / "B60/expected.csv"):
            self.assertEqual(e["期待判定"], got[e["対象ID"]], e["対象ID"])
        self.assertEqual(3, r["summary"]["不正行"])
        self.assertEqual(1, r["summary"]["未登録の対象"])


if __name__ == "__main__":
    unittest.main()
