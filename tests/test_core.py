"""実行: python -m unittest discover tests"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import core  # noqa: E402
import server  # noqa: E402


def one(*files, **dates):
    """CSV文字列などを渡し、1業務分の結果と {ファイル名: 行} を返す。"""
    got = core.run([(n, d if isinstance(d, bytes) else d.encode("utf-8")) for n, d in files], dates)
    r = got["results"][0]
    return r, {o["file"]: o["rows"] for o in r["outputs"]}


def texts(r, level):
    return [i for i in r["issues"] if i[0] == level]


class Samples(unittest.TestCase):
    def test_samples_match_expected(self):
        files = [(p.name, p.read_bytes()) for p in (ROOT / "samples").rglob("*") if p.is_file()]
        got = core.run(files)
        self.assertEqual(len(got["results"]), 11)
        with tempfile.TemporaryDirectory() as t:
            out = server.save(got, Path(t))
            made = {p.relative_to(out).as_posix(): p.read_bytes() for p in out.glob("B*/*.csv")}
        want = {p.relative_to(ROOT / "expected").as_posix(): p.read_bytes()
                for p in (ROOT / "expected").glob("B*/*.csv")}
        self.assertEqual(made.keys(), want.keys())
        for k in want:
            self.assertEqual(made[k].replace(b"\r\n", b"\n"), want[k].replace(b"\r\n", b"\n"), k)


class Rules(unittest.TestCase):
    def test_b06_order_hold_unassigned(self):
        rule = "品名,制作班\n名刺,小物班\n冊子,冊子班\n"
        req = ("依頼ID,顧客,品名,優先度,希望日\nP3,a,名刺,通常,2026-11-01\nP2,a,名刺,至急,2026-11-09\n"
               "P1,a,名刺,至急,2026-11-09\nP4,a,名刺,保留,2026-11-01\nP5,a,のぼり,通常,2026-11-01\n")
        r, o = one(("制作依頼.csv", req), ("担当ルール.csv", rule))
        self.assertEqual([x[0] for x in o["小物班.csv"]], ["P1", "P2", "P3"])
        self.assertEqual(o["冊子班.csv"], [])
        self.assertIn("未割当", texts(r, "エラー")[0][3])
        self.assertEqual(texts(r, "エラー")[0][1:3], ("制作依頼.csv", 6))

    def test_b06_without_rule_stops(self):
        r, o = one(("制作依頼.csv", "依頼ID,顧客,品名,優先度,希望日\nP1,a,名刺,通常,2026-11-01\n"))
        self.assertEqual((r["status"], o), ("処理できません", {}))

    def test_b11_due_today_is_not_late(self):
        _, o = one(("a.csv", "案件ID,顧客,品名,納期,状態\nJ1,a,b,2026-11-25,制作中\nJ2,a,b,2026-11-24,制作中\n"
                             "J3,a,b,2026/11/1,未着手\nJ4,a,b,2026-11-01,完了\n"))
        self.assertEqual([(x[0], x[4]) for x in o["遅延一覧.csv"]], [("J3", 24), ("J2", 1)])

    def test_b13_fee(self):
        _, o = one(("a.csv", "案件ID,顧客,校正状態,修正回数\nJ1,a,初校,1\nJ2,a,再校,2\nJ3,a,再校,5\nJ4,a,校了,9\n"))
        self.assertEqual([x[3:] for x in o["超過確認.csv"]], [[2, 0], [5, 9000]])

    def test_b14_capacity_from_csv(self):
        plan = "案件ID,制作班,予定作業分,状態\nJ1,D1,100,未完了\nJ2,D1,50,完了\nJ3,D9,5,未完了\n"
        r, o = one(("制作予定.csv", plan), ("班別残容量.csv", "制作班,本日残容量分\nD1,60\nD2,10\n"))
        self.assertEqual(o["班別残工数.csv"], [["D1", 1, 100, 60, 40], ["D2", 0, 0, 10, 0]])
        self.assertEqual(len(texts(r, "エラー")), 1)

    def test_b16_rounds_up_without_float_error(self):
        _, o = one(("a.csv", "案件ID,品名,受注部数,予備率％\nJ1,a,50,5\nJ2,a,100,7\nJ3,a,1000,1.1\nJ4,a,100,0\n"))
        self.assertEqual([x[3] for x in o["製造指示.csv"]], [3, 7, 11, 0])

    def test_b18_next_business_day(self):
        for d, want in [("2026-11-13", "2026-11-16"), ("2026-11-20", "2026-11-24"), ("2026-11-02", "2026-11-04"),
                        ("2026-09-18", "2026-09-24"), ("2026-11-17", "2026-11-18")]:
            self.assertEqual(core.next_business_day(date.fromisoformat(d)).isoformat(), want)

    def test_b18_empty_factory_still_output(self):
        _, o = one(("a.csv", "案件ID,品名,工場,予定日\nJ1,a,本社,2026-11-24\n"), B18="2026-11-20")
        self.assertEqual(o, {"本社.csv": [["J1", "a", "2026-11-24"]], "第二工場.csv": []})

    def test_b19_threshold_before_rounding(self):
        _, o = one(("a.csv", "案件ID,品名,予定分,超過分\nJ1,a,100,20\nJ2,a,10000,1999\nJ3,a,80,17\n"))
        self.assertEqual([(x[0], x[3], x[4]) for x in o["超過案件.csv"]], [("J1", 120, "20.0"), ("J3", 97, "21.3")])

    def test_b20_three_days(self):
        _, o = one(("a.csv", "案件ID,状態,ボール保持者,最終更新日\nJ2,制作中,営業,2026-11-27\nJ1,制作中,営業,2026-11-01\n"
                             "J3,制作中,顧客,2026-11-28\nJ4,完了,制作,2026-11-01\n"))
        self.assertEqual(o["滞留通知.csv"], [["営業", 2, "J1;J2"]])


class BadInput(unittest.TestCase):
    def test_b53_missing_and_duplicates_keep_all_lines(self):
        item = {"line_no": 1, "product_code": "P1", "qty": 5}
        doc = {"orders": [{"order_id": "W1", "customer": "a", "items": [item, {**item, "line_no": 2}, {"line_no": 3, "qty": 1}]},
                          {"order_id": "W1", "items": [{**item, "qty": -1}]}, {"order_id": "W2", "customer": "a", "items": []}]}
        r, o = one(("x.json", json.dumps(doc)))
        self.assertEqual(len(o["制作明細.csv"]), 4)
        self.assertEqual(o["制作明細.csv"][2], ["W1", "a", "3", "", "1"])
        self.assertEqual(len(texts(r, "注意")), 2)   # 同じ商品・数量、同じ受注ID
        self.assertEqual(len(texts(r, "エラー")), 4)  # 商品コード欠損、顧客欠損、数量不正、明細なし

    def test_broken_json(self):
        r, _ = one(("受注データ.json", '{"orders": ['))
        self.assertEqual(r["status"], "処理できません")

    def test_b54_column_order_duplicates_bad_minutes(self):
        a = "案件ID,班,工程,日付,作業分\nJ2,A班,校正,2026-11-01,10\nJ2,A班,校正,2026-11-01,10\n"
        b = "作業分,日付,工程,班,案件ID\n30,2026-11-02,制作,B班,J1\nx,2026-11-02,制作,B班,J3\n"
        r, o = one(("A班.csv", a), ("B班.csv", b.encode("cp932")), ("C班.csv", "案件ID,班,工程,日付,作業分\nJ4,C班,出力,2026-11-01,1\n"))
        self.assertEqual([x[0] for x in o["統合日報.csv"]], ["J1", "J2", "J2", "J3", "J4"])
        self.assertEqual(o["班別工程集計.csv"], [["A班", "校正", 20], ["B班", "制作", 30], ["C班", "出力", 1]])
        self.assertEqual([i[1:3] for i in texts(r, "注意")], [("A班.csv", 3)])
        self.assertEqual([i[1:3] for i in texts(r, "エラー")], [("B班.csv", 3)])

    def test_missing_column_short_row_and_same_kind_twice(self):
        r, o = one(("制作指示.csv", "案件ID,品名,部数\nJ1,a,1\n"))
        self.assertEqual((r["status"], o), ("処理できません", {}))
        r, _ = one(("制作指示.csv", "案件ID,品名,部数,印刷面\nJ1,a,1\n"))
        self.assertEqual(r["status"], "要修正")
        good = "案件ID,品名,部数,印刷面\nJ1,a,1,片面\n"
        r, o = one(("a.csv", good), ("b.csv", good))
        self.assertEqual((r["status"], o), ("処理できません", {}))

    def test_unrelated_file_is_skipped(self):
        got = core.run([("x.csv", "氏名,部署\na,b\n".encode()), ("y.xlsx", b"broken")])
        self.assertEqual((got["results"], len(got["skipped"])), ([], 2))


if __name__ == "__main__":
    unittest.main()
