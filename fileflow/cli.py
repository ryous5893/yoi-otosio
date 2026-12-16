"""コマンドライン入口。

    python -m fileflow tasks                          業務一覧
    python -m fileflow preview B08 --source DIR       プレビュー（ファイルは変更しない）
    python -m fileflow run B08 --source DIR --fingerprint XXXX
    python -m fileflow run B30 --shipments a.csv --slips DIR
    python -m fileflow batch jobs.json                一括処理
    python -m fileflow history [--id N]               実行履歴
    python -m fileflow detect PATH                    形式から処理を推定
    python -m fileflow serve [--port 8765]            画面（ブラウザ）で操作
"""
from __future__ import annotations

import argparse
import json
import sys

from .detect import detect
from .runner import STATUS_LABELS, RunError, Runner
from .tasks import REGISTRY

LEVEL_MARK = {"ok": "  ", "skip": "- ", "warn": "! ", "error": "x "}


def _add_task_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("task", choices=sorted(REGISTRY), help="業務ID")
    names = sorted({prm.name for t in REGISTRY.values() for prm in t.params})
    for n in names:
        p.add_argument(f"--{n.replace('_', '-')}", dest=n)
    p.add_argument("--json", action="store_true", help="結果をJSONで出力")
    p.add_argument("--all", action="store_true", help="明細をすべて表示（既定は要確認のみ＋先頭20件）")


def _params(args, task_id: str) -> dict:
    return {p.name: getattr(args, p.name) for p in REGISTRY[task_id].params if getattr(args, p.name, None) is not None}


def _print_result(r: dict, show_all: bool) -> None:
    print(f"[run {r['run_id']}] {r['task']} {r['mode']} → {r['status_label']} ({r['elapsed_sec']} 秒)")
    for k, v in r["summary"].items():
        if k == "欠落ファイル" and not v:
            continue
        print(f"  {k}: {v}")
    items = r["items"]
    shown = items if show_all else [i for i in items if i["level"] in ("warn", "error")] or items[:20]
    if shown:
        print("明細:")
    for i in shown:
        arrow = f" → {i['target']}" if i["target"] else ""
        msg = f"  ({i['message']})" if i["message"] else ""
        print(f" {LEVEL_MARK.get(i['level'], '  ')}[{i['status']}] {i['source']}{arrow}{msg}")
    if not show_all and len(shown) < len(items):
        print(f"  …ほか {len(items) - len(shown)} 件（--all で全件）")
    if r.get("fingerprint") and r["mode"] == "preview":
        print(f"\n照合値: {r['fingerprint']}")
        print(f"内容を確認したら: python -m fileflow run {r['task']} ... --fingerprint {r['fingerprint']}")
    if r.get("output_dir"):
        print(f"\n出力先: {r['output_dir']}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="fileflow", description="ファイル受付・処理アプリ")
    ap.add_argument("--home", help="履歴と出力の保存先（既定: ./fileflow_data または環境変数 FILEFLOW_HOME）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tasks", help="業務一覧と入力形式")
    _add_task_args(sub.add_parser("preview", help="プレビュー（ファイルを変更しない）"))
    p_run = sub.add_parser("run", help="実行して結果を保存")
    _add_task_args(p_run)
    p_run.add_argument("--fingerprint", help="改名系(B08/B56)はプレビューで表示された照合値が必要")
    p_batch = sub.add_parser("batch", help="JSONに書いた複数業務を一括処理")
    p_batch.add_argument("jobs")
    p_hist = sub.add_parser("history", help="実行履歴")
    p_hist.add_argument("--id", type=int)
    p_hist.add_argument("--limit", type=int, default=20)
    p_det = sub.add_parser("detect", help="ファイル・フォルダの形式から処理を推定")
    p_det.add_argument("path")
    p_sav = sub.add_parser("savings", help="計測記録CSVから業務一覧との比較表（月間削減見込み）を作る")
    p_sav.add_argument("record", help="計測記録CSV（docs/計測記録_テンプレート.csv の形式）")
    p_srv = sub.add_parser("serve", help="ブラウザ画面を起動")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    runner = Runner(args.home)

    if args.cmd == "tasks":
        for t in REGISTRY.values():
            print(f"{t.id} {t.name}（{t.unit}）\n    {t.description}\n    入力: {t.input_formats}")
            for p in t.params:
                req = "必須" if p.required else "任意"
                print(f"      --{p.name.replace('_', '-'):<14} {p.label}（{req}）{' ' + p.help if p.help else ''}")
        return 0
    if args.cmd in ("preview", "run"):
        try:
            r = runner.execute(args.task, _params(args, args.task), args.cmd,
                               fingerprint=getattr(args, "fingerprint", None))
        except RunError as e:
            print(f"[run {e.run_id}] エラー: {e.cause}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
        else:
            _print_result(r, args.all)
        return 0 if r["status"] in ("success", "review") else 1
    if args.cmd == "batch":
        with open(args.jobs, encoding="utf-8") as f:
            jobs = json.load(f)
        res = runner.execute_batch(jobs["jobs"] if isinstance(jobs, dict) else jobs)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if all(x["status"] != "error" for x in res["results"]) else 1
    if args.cmd == "history":
        if args.id:
            run = runner.history.get_run(args.id)
            if not run:
                print("該当なし", file=sys.stderr)
                return 1
            print(json.dumps(run, ensure_ascii=False, indent=2))
            return 0
        for r in runner.history.list_runs(args.limit):
            print(f"{r['id']:>5} {r['started_at']} {r['task']} {r['mode']:<7} {STATUS_LABELS.get(r['status'], r['status']):<5}"
                  f" {r['output_dir'] or ''}{'  ' + r['error'] if r['error'] else ''}")
        return 0
    if args.cmd == "detect":
        for s in detect(args.path):
            print(f"{s['task']} {REGISTRY[s['task']].name}: --{s['param'].replace('_', '-')} {s['path']}  （{s['reason']}）")
        return 0
    if args.cmd == "savings":
        from .savings import report
        print(report(args.record))
        return 0
    if args.cmd == "serve":
        from .web import serve
        serve(runner, args.port, open_browser=not args.no_browser)
        return 0
    return 1
