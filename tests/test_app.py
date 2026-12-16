"""履歴・一括処理・形式判定・画面API・個別ルールのテスト。"""
from __future__ import annotations

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from fileflow.detect import detect
from fileflow.tasks.b17_latest import parse_version
from fileflow.tasks.b59_storage import parse_size
from fileflow.web import make_handler
from tests.helpers import SAMPLES, TempCase


class HistoryTest(TempCase):
    def test_history_records_inputs_outputs_and_errors(self):
        r = self.runner.execute("B55", {"log": str(SAMPLES / "B55/inspection.log")}, "run")
        run = self.runner.history.get_run(r["run_id"])
        self.assertEqual("review", run["status"])
        self.assertEqual(str(SAMPLES / "B55/inspection.log"), run["params"]["log"])
        self.assertTrue(run["output_dir"])
        self.assertTrue(any(p.endswith("不良明細.csv") for p in run["outputs"]))
        self.assertEqual(len(r["items"]), len(run["items"]))
        with self.assertRaises(Exception):
            self.runner.execute("B55", {"log": str(self.tmp / "nothing.log")}, "run")
        last = self.runner.history.list_runs(1)[0]
        self.assertEqual("error", last["status"])
        self.assertIn("nothing.log", last["error"])

    def test_outputs_never_overwrite(self):
        a = self.runner.execute("B60", {"targets": str(SAMPLES / "B60/targets.csv"), "log": str(SAMPLES / "B60/backup.log")}, "run")
        b = self.runner.execute("B60", {"targets": str(SAMPLES / "B60/targets.csv"), "log": str(SAMPLES / "B60/backup.log")}, "run")
        self.assertNotEqual(a["output_dir"], b["output_dir"])

    def test_batch(self):
        jobs = [
            {"task": "B55", "params": {"log": str(SAMPLES / "B55/inspection.log")}},
            {"task": "B60", "params": {"targets": str(SAMPLES / "B60/targets.csv"), "log": str(SAMPLES / "B60/backup.log")}},
            {"task": "B17", "params": {}},  # 必須パラメータ不足 → この業務だけエラー
        ]
        res = self.runner.execute_batch(jobs)
        self.assertEqual(["review", "review", "error"], [x["status"] for x in res["results"]])
        runs = self.runner.history.list_runs(3)
        self.assertEqual({res["batch_id"]}, {r["batch_id"] for r in runs})


class DetectTest(TempCase):
    def test_detect(self):
        tasks = lambda p: {s["task"] for s in detect(str(p))}
        self.assertIn("B51", tasks(SAMPLES / "B51/mails"))
        self.assertIn("B56", tasks(SAMPLES / "B56/input"))
        self.assertIn("B08", tasks(SAMPLES / "B08/input"))
        self.assertIn("B55", tasks(SAMPLES / "B55/inspection.log"))
        self.assertIn("B60", tasks(SAMPLES / "B60/backup.log"))
        self.assertIn("B17", tasks(SAMPLES / "B17/ledger.csv"))
        self.assertIn("B30", tasks(SAMPLES / "B30/shipments.csv"))
        self.assertIn("B59", tasks(SAMPLES / "B59/monitor.csv"))


class RuleTest(unittest.TestCase):
    def test_versions(self):
        self.assertGreater(parse_version("1.10"), parse_version("1.9"))
        self.assertEqual(parse_version("v2.0"), parse_version("2"))
        self.assertEqual((3,), parse_version("第3版"))
        self.assertEqual((1,), parse_version("初版"))
        self.assertEqual((4,), parse_version("rev4"))
        self.assertIsNone(parse_version("最終"))
        self.assertIsNone(parse_version("final"))

    def test_sizes(self):
        G = 1024 ** 3
        self.assertEqual(120 * G, parse_size("120GB")[0])
        self.assertEqual(512 * G, parse_size("0.5 TB")[0])
        self.assertEqual(500 * 1024 ** 2, parse_size("500MB")[0])
        self.assertEqual(int(1.2 * 1024 * G), int(parse_size("1.2T")[0]))
        self.assertEqual(95.5 * G, parse_size("95.5GiB")[0])
        self.assertEqual(40 * G, parse_size("40", "G")[0])
        self.assertIsNone(parse_size("40")[0])
        self.assertIn("取得失敗", parse_size("N/A")[1])


class WebTest(TempCase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.runner))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def req(self, method, path, body=None, host="127.0.0.1"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": f"{host}:{self.port}", "Content-Type": "application/json"}
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_index_tasks_execute_history(self):
        st, html = self.req("GET", "/")
        self.assertEqual(200, st)
        self.assertIn("ファイル受付・処理".encode("utf-8"), html)
        st, data = self.req("GET", "/api/tasks")
        self.assertEqual(9, len(json.loads(data)["tasks"]))
        st, data = self.req("POST", "/api/execute", {"task": "B55", "mode": "run",
                                                       "params": {"log": str(SAMPLES / "B55/inspection.log")}})
        self.assertEqual(200, st)
        r = json.loads(data)
        st, data = self.req("GET", "/api/history")
        self.assertEqual(r["run_id"], json.loads(data)["runs"][0]["id"])
        csv_path = next(p for p in r["outputs"] if p.endswith("不良明細.csv"))
        from urllib.parse import quote
        st, body = self.req("GET", f"/api/output?run={r['run_id']}&path={quote(csv_path)}")
        self.assertEqual(200, st)
        self.assertIn("不良種別".encode("utf-8"), body)
        st, _ = self.req("GET", f"/api/output?run={r['run_id']}&path={quote(str(SAMPLES / 'B55/inspection.log'))}")
        self.assertEqual(404, st, "出力以外のファイルは読めない")

    def test_rejects_foreign_host(self):
        st, _ = self.req("GET", "/api/tasks", host="evil.example.com")
        self.assertEqual(403, st)

    def test_error_reports_run_id(self):
        st, data = self.req("POST", "/api/execute", {"task": "B08", "mode": "run", "params": {"source": str(self.tmp)}})
        self.assertEqual(400, st)
        self.assertIn("run_id", json.loads(data))


if __name__ == "__main__":
    unittest.main()


class SavingsTest(TempCase):
    def test_formula_and_report(self):
        from fileflow.savings import monthly_saving_hours, report
        self.assertAlmostEqual((420 - 120) * 60 / 3600, monthly_saving_hours("B08", 120))
        rec = self.tmp / "rec.csv"
        rec.write_text("業務ID,区分,回,秒,計測日,計測者,条件メモ\nB08,現行,1,400,,,\nB08,導入後,1,100,,,\nB08,導入後,2,140,,,\n",
                       encoding="utf-8")
        out = report(str(rec))
        self.assertIn("| B08 |", out)
        self.assertIn("120（2回: 100, 140）", out)
        self.assertIn("| 5.0 |", out)
        self.assertIn("| B15 | 案件50行・現行0回/導入後0回 | 480 | 未計測 | 未計測 | — |", out)
