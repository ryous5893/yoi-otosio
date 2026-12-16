"""改名・仕分けの安全性: 同名、再実行、移動途中のエラー、欠落・上書きがないこと。"""
from __future__ import annotations

import hashlib
import os
import unittest
from pathlib import Path
from unittest import mock

from fileflow import fsops
from fileflow.fsops import DestinationExists, safe_move
from fileflow.runner import RunError
from tests.helpers import TempCase


def snapshot(root: Path) -> dict[str, str]:
    """フォルダ配下の全ファイルの内容ハッシュ → 相対パス。"""
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            p = Path(dirpath) / f
            out[hashlib.sha256(p.read_bytes()).hexdigest()] = str(p.relative_to(root))
    return out


class RenameSafetyTest(TempCase):
    def make(self, names: list[str], folder: str = "in") -> Path:
        d = self.tmp / folder
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / n).write_text(f"content of {n}", encoding="utf-8")
        return d

    def preview(self, task, src, **kw):
        return self.runner.execute(task, {"source": str(src), **kw}, "preview")

    def apply(self, task, src, **kw):
        p = self.preview(task, src, **kw)
        return self.runner.execute(task, {"source": str(src), **kw}, "run", fingerprint=p["fingerprint"])

    def test_no_loss_and_no_overwrite_on_sample(self):
        work = self.copy_sample("B56/input")
        before = snapshot(work)
        r = self.apply("B56", work)
        after = snapshot(work)
        self.assertEqual(set(before), set(after), "内容の欠落・上書きがない")
        self.assertEqual(len(before), len(after))
        self.assertEqual(0, r["summary"]["欠落"])

    def test_rerun_is_idempotent(self):
        work = self.copy_sample("B08/input")
        self.apply("B08", work)
        first = snapshot(work)
        r2 = self.preview("B08", work)
        self.assertEqual(0, r2["summary"].get("改名予定", 0))
        with self.assertRaises(RunError):  # 改名予定0件でも照合値なしの実行は拒否
            self.runner.execute("B08", {"source": str(work)}, "run")
        self.runner.execute("B08", {"source": str(work)}, "run", fingerprint=r2["fingerprint"])
        self.assertEqual(first, snapshot(work))

    def test_fingerprint_mismatch_blocks_run(self):
        src = self.make(["見積書_A商事_20261201.pdf"])
        p = self.preview("B08", src)
        (src / "請求書_B工業_20261202.pdf").write_text("new", encoding="utf-8")  # プレビュー後に増えた
        with self.assertRaises(RunError) as cm:
            self.runner.execute("B08", {"source": str(src)}, "run", fingerprint=p["fingerprint"])
        self.assertIn("プレビュー後", str(cm.exception.cause))
        self.assertTrue((src / "見積書_A商事_20261201.pdf").exists(), "何も変更していない")
        run = self.runner.history.get_run(cm.exception.run_id)
        self.assertEqual("error", run["status"])  # 例外も履歴に残る

    def test_failure_midway_then_resume(self):
        names = [f"見積書_A商事_202612{d:02d}.pdf" for d in range(1, 7)]
        src = self.make(names)
        before = snapshot(src)
        real = fsops.safe_move
        calls = {"n": 0}

        def flaky(a, b):
            calls["n"] += 1
            if calls["n"] == 3:
                raise PermissionError("ファイルが開かれています（テスト用の擬似エラー）")
            return real(a, b)

        with mock.patch.object(fsops, "safe_move", flaky):
            r = self.apply("B08", src)
        self.assertEqual("partial", r["status"])
        self.assertEqual(5, r["summary"]["完了"])
        self.assertEqual(1, r["summary"]["失敗"])
        failed = [i for i in r["items"] if i["status"] == "失敗"]
        self.assertIn("PermissionError", failed[0]["message"])
        self.assertEqual(set(before), set(snapshot(src)), "失敗しても欠落なし")
        # 再実行すると失敗した1件だけが対象になる
        p2 = self.preview("B08", src)
        self.assertEqual(1, p2["summary"]["改名予定"])
        r2 = self.apply("B08", src)
        self.assertEqual("success", r2["status"])
        self.assertEqual(sorted(f"202612{d:02d}_見積書_A商事.pdf" for d in range(1, 7)), sorted(os.listdir(src)))

    def test_destination_appears_after_preview(self):
        src = self.make(["見積書_A商事_20261201.pdf"])
        p = self.preview("B08", src)
        real = fsops.safe_move

        def racing(a, b):  # 計画後・移動直前に移動先が作られた
            Path(b).write_text("someone else", encoding="utf-8")
            return real(a, b)

        with mock.patch.object(fsops, "safe_move", racing):
            r = self.runner.execute("B08", {"source": str(src)}, "run", fingerprint=p["fingerprint"])
        self.assertEqual("partial", r["status"])
        self.assertEqual("someone else", (src / "20261201_見積書_A商事.pdf").read_text(encoding="utf-8"))
        self.assertTrue((src / "見積書_A商事_20261201.pdf").exists())

    def test_suffix_mode(self):
        src = self.make(["請求書_D物産_20261210.pdf", "請求書_D物産_20261210 (1).pdf", "20261211_納品書_E運輸.pdf",
                         "納品書_E運輸_20261211.pdf"])
        r = self.apply("B08", src, on_conflict="suffix")
        names = sorted(os.listdir(src))
        self.assertEqual(["20261210_請求書_D物産.pdf", "20261210_請求書_D物産_2.pdf",
                          "20261211_納品書_E運輸.pdf", "20261211_納品書_E運輸_2.pdf"], names)
        self.assertEqual(0, r["summary"]["欠落"])

    def test_existing_identical_content_is_reported(self):
        src = self.make([])
        (src / "20261201_見積書_A商事.pdf").write_text("same", encoding="utf-8")
        (src / "見積書_A商事_2026-12-01.pdf").write_text("same", encoding="utf-8")
        (src / "x").mkdir()
        p = self.preview("B08", src)
        conflict = [i for i in p["items"] if i["status"] == "衝突"]
        self.assertEqual(1, len(conflict))
        self.assertIn("同一内容", conflict[0]["message"])
        # 出力先フォルダ側に同一内容のファイルがある場合
        dest = self.tmp / "out"
        dest.mkdir()
        (dest / "20261202_請求書_B工業.pdf").write_text("dup", encoding="utf-8")
        src2 = self.make([], folder="in2")
        (src2 / "請求書_B工業_20261202.pdf").write_text("dup", encoding="utf-8")
        p2 = self.preview("B08", src2, dest=str(dest))
        self.assertIn("同一内容", p2["items"][0]["message"])

    def test_move_order_chain_and_cycle(self):
        from fileflow.tasks.renamer import CONFLICT, MOVE, Entry, RenameTask
        d = str(self.tmp)
        j = lambda n: os.path.join(d, n)
        # a→b, b→c: b を先に動かす
        a = Entry(j("a"), "a", 1, 0, dst=j("b"))
        b = Entry(j("b"), "b", 1, 0, dst=j("c"))
        self.assertEqual([b, a], RenameTask._order([a, b]))
        # x→y, y→x: 循環は衝突として動かさない
        x = Entry(j("x"), "x", 1, 0, dst=j("y"))
        y = Entry(j("y"), "y", 1, 0, dst=j("x"))
        self.assertEqual([], RenameTask._order([x, y]))
        self.assertEqual({CONFLICT}, {x.status, y.status})
        # 依存先（q）が衝突で動けないなら、q の場所へ動く予定だった p も衝突にする（実ファイルで確認）
        for n in ("p", "q", "r"):
            Path(j(n)).write_text(n, encoding="utf-8")
        p = Entry(j("p"), "p", 1, 0, dst=j("q"))
        q = Entry(j("q"), "q", 1, 0, dst=j("r"))  # r が既にあるので q は衝突
        RenameTask._resolve(RenameTask.__new__(RenameTask), [p, q], "skip")
        self.assertEqual([], RenameTask._order([p, q]))
        self.assertEqual((CONFLICT, CONFLICT), (p.status, q.status))
        # q が動ける場合は q → p の順に動かす
        os.remove(j("r"))
        p = Entry(j("p"), "p", 1, 0, dst=j("q"))
        q = Entry(j("q"), "q", 1, 0, dst=j("r"))
        RenameTask._resolve(RenameTask.__new__(RenameTask), [p, q], "skip")
        self.assertEqual([q, p], RenameTask._order([p, q]))
        self.assertEqual((MOVE, MOVE), (p.status, q.status))

    def test_move_to_other_dest(self):
        src = self.make(["見積書_A商事_20261201.pdf"])
        dest = self.tmp / "out"
        dest.mkdir()
        r = self.apply("B08", src, dest=str(dest))
        self.assertEqual(["20261201_見積書_A商事.pdf"], os.listdir(dest))
        self.assertEqual([], os.listdir(src))
        self.assertEqual(1, r["summary"]["完了"])

    def test_case_only_rename(self):
        src = self.make(["20261201_見積書_A商事.PDF"])
        r = self.apply("B08", src)
        self.assertEqual(["20261201_見積書_A商事.pdf"], os.listdir(src))
        self.assertEqual(0, r["summary"]["欠落"])

    def test_b56_unknown_carrier_stays(self):
        src = self.make(["福山_20261206_111122223333.pdf", "ヤマト_20261201_451234567801.pdf"])
        self.apply("B56", src)
        self.assertTrue((src / "福山_20261206_111122223333.pdf").exists())
        self.assertTrue((src / "ヤマト運輸" / "20261201_ヤマト運輸_451234567801.pdf").exists())


class SafeMoveTest(TempCase):
    def test_refuses_overwrite(self):
        a, b = self.tmp / "a.txt", self.tmp / "b.txt"
        a.write_text("A", encoding="utf-8")
        b.write_text("B", encoding="utf-8")
        with self.assertRaises(DestinationExists):
            safe_move(str(a), str(b))
        self.assertEqual("A", a.read_text(encoding="utf-8"))
        self.assertEqual("B", b.read_text(encoding="utf-8"))

    def test_copy_fallback_cleans_partial_destination(self):
        a, b = self.tmp / "a.bin", self.tmp / "b.bin"
        a.write_bytes(b"x" * 1000)
        with mock.patch("shutil.copyfileobj", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                fsops._copy_then_delete(str(a), str(b))
        self.assertTrue(a.exists(), "元ファイルは残る")
        self.assertFalse(b.exists(), "途中まで書いた移動先は消す")

    def test_copy_fallback_moves(self):
        a, b = self.tmp / "a.bin", self.tmp / "b.bin"
        a.write_bytes(b"y" * 1000)
        fsops._copy_then_delete(str(a), str(b))
        self.assertFalse(a.exists())
        self.assertEqual(b"y" * 1000, b.read_bytes())


if __name__ == "__main__":
    unittest.main()
