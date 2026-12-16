"""受付（1つのフォルダをまとめて取り込み、振り分けて全業務を実行）のテスト。"""
from __future__ import annotations

import os
import shutil
import unittest
from pathlib import Path

from fileflow.intake import classify, load_intake, run_intake
from fileflow.runner import RunError
from tests.helpers import SAMPLES, TempCase, read_expected, table
from tests.test_rename_safety import snapshot

BOX = SAMPLES / "受付サンプル" / "受付フォルダ"


class IntakeTest(TempCase):
    def setUp(self):
        super().setUp()
        self.box = self.tmp / "受付フォルダ"
        shutil.copytree(BOX, self.box)

    def preview(self, **kw):
        return run_intake(self.runner, [str(self.box)], "preview", **kw)

    def test_classification_matches_expected(self):
        expected = {r["ファイル"]: r["期待する種類"] for r in read_expected(SAMPLES / "受付サンプル/受付サンプル_expected.csv")}
        got = {e.rel.replace("\\", "/"): e.kind for e in classify([str(self.box)])}
        self.assertEqual(expected, got)

    def test_preview_runs_all_tasks_without_changes(self):
        before = snapshot(self.box)
        r = self.preview()
        self.assertEqual(snapshot(self.box), before, "プレビューでは何も変更しない")
        self.assertEqual(["B51", "B15", "B17", "B30", "B55", "B59", "B60", "B08", "B56"], [j["task"] for j in r["jobs"]])
        self.assertTrue(all(j["status"] != "error" for j in r["jobs"]))
        self.assertIn("B08", r["fingerprints"])
        self.assertIn("B56", r["fingerprints"])
        self.assertIsNone(r["output_dir"])
        # 業務別の結果は、業務ごとに実行した場合の正解と一致する
        b30 = next(j for j in r["jobs"] if j["task"] == "B30")
        got = {row["出荷番号"]: row["判定"] for row in table(b30, "添付検査結果")}
        for e in read_expected(SAMPLES / "B30/expected.csv"):
            self.assertEqual(e["期待判定"], got[e["出荷番号"]])
        b56 = next(j for j in r["jobs"] if j["task"] == "B56")
        self.assertEqual(12, b56["summary"]["改名予定"])
        # 要確認一覧に各業務と受付（未分類）の項目がまとまっている
        tasks = {x["task"] for x in r["review"]}
        self.assertTrue({"受付", "B30", "B51", "B55", "B59", "B60", "B08", "B56"} <= tasks)
        # 履歴: 受付1件＋内訳9件、一覧には受付だけが出る
        top = self.runner.history.list_runs(10, top_only=True)
        self.assertEqual("INTAKE", top[0]["task"])
        self.assertEqual(9, len(self.runner.history.children(f"intake-{r['run_id']}")))

    def test_run_moves_files_safely_and_saves_one_output_folder(self):
        before = snapshot(self.box)
        p = self.preview()
        r = run_intake(self.runner, [str(self.box)], "run", confirm=p["fingerprints"])
        self.assertEqual(set(before), set(snapshot(self.box)), "欠落・上書きなし")
        out = Path(r["output_dir"])
        for name in ("受付一覧.csv", "要確認一覧.csv", "業務別結果.csv", "summary.json"):
            self.assertTrue((out / name).exists(), name)
        subdirs = sorted(d.name.split("_")[0] for d in out.iterdir() if d.is_dir())
        self.assertEqual(sorted(["B51", "B15", "B17", "B30", "B55", "B59", "B60", "B08", "B56"]), subdirs)
        self.assertTrue((self.box / "配送伝票" / "ヤマト運輸" / "20261201_ヤマト運輸_451234567801.pdf").exists())
        self.assertTrue((self.box / "書類" / "20261201_見積書_A商事.pdf").exists())
        # 既存の仕分け済みファイルは上書きされていない
        self.assertIn("既存の仕分け済み伝票", (self.box / "配送伝票/佐川急便/20261209_佐川急便_123456789015.pdf").read_text(encoding="utf-8"))
        # 再実行: 改名予定は0件、仕分け済みフォルダの中を二重に仕分けない
        p2 = self.preview()
        renames = {j["task"]: j["summary"].get("改名予定", 0) for j in p2["jobs"] if j["task"] in ("B08", "B56")}
        self.assertEqual({"B08": 0, "B56": 0}, renames)
        # 履歴から受付1回分を読み出せる
        h = load_intake(self.runner, r["run_id"])
        self.assertEqual(9, len(h["jobs"]))
        self.assertEqual(len(r["review"]), len(h["review"]))

    def test_run_requires_confirmation_and_detects_changes(self):
        p = self.preview()
        with self.assertRaises(RunError):
            run_intake(self.runner, [str(self.box)], "run")
        (self.box / "書類" / "請求書_B工業_20261230.pdf").write_text("late", encoding="utf-8")
        with self.assertRaises(RunError) as cm:
            run_intake(self.runner, [str(self.box)], "run", confirm=p["fingerprints"])
        self.assertIn("プレビュー後", str(cm.exception.cause))
        self.assertTrue((self.box / "書類" / "見積書_A商事_20261201.pdf").exists(), "何も変更していない")

    def test_missing_inputs_are_reported(self):
        r = run_intake(self.runner, [str(self.box / "配送伝票")], "preview")
        self.assertEqual(["B56"], [j["task"] for j in r["jobs"]])  # 配送レコードがないので B30 は実行しない
        sh = [f for f in r["files"] if f["rel"].endswith("SH20261210-001_987078600666.pdf")][0]
        self.assertEqual("未分類", sh["kind"])
        self.assertIn("配送レコードCSVが受付にありません", sh["reason"])
        # 配送レコードだけあって伝票がない場合は「入力不足」として知らせる
        r2 = run_intake(self.runner, [str(self.box / "データ" / "shipments.csv")], "preview")
        self.assertEqual([], r2["jobs"])
        self.assertTrue(any(n["status"] == "入力不足" and n["source"].startswith("B30") for n in r2["notes"]))

    def test_settings_are_passed(self):
        r = self.preview(settings={"crit_pct": "50", "max_age_days": "7"})
        b59 = next(j for j in r["jobs"] if j["task"] == "B59")
        b60 = next(j for j in r["jobs"] if j["task"] == "B60")
        self.assertGreater(b59["summary"]["危険"], 4)
        self.assertEqual(0, b60["summary"]["期限超過"])


if __name__ == "__main__":
    unittest.main()
