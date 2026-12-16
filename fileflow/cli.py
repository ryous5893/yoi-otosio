"""コマンドライン入口。

    python -m fileflow tasks                          業務一覧
    python -m fileflow preview B08 --source DIR       プレビュー（ファイルは変更しない）
    python -m fileflow run B08 --source DIR --fingerprint XXXX
    python -m fileflow run B30 --shipments a.csv --slips DIR
    python -m fileflow batch jobs.json                一括処理
    python -m fileflow history [--id N]               実行履歴
    python -m fileflow intake 受付フォルダ             受付（振り分けて全業務をプレビュー）
    python -m fileflow intake 受付フォルダ --run --confirm intake=..,B08=..,B56=..
    python -m fileflow serve [--port 8765]            画面（ブラウザ）で操作
"""
from __future__ import annotations

import argparse
import json
import sys

from .intake import classify, run_intake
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


def _print_intake(r: dict) -> None:
    s = r["summary"]
    print(f"[受付 {r['run_id']}] {'プレビュー（何も変更していません）' if r['mode'] == 'preview' else '実行'} → {r['status_label']} ({r['elapsed_sec']} 秒)")
    print(f"  取り込み {s['取り込んだファイル数']} 件／振り分け済み {s['振り分け済み']}／未分類 {s['未分類']}／一時ファイル {s['対象外（一時ファイル）']}")
    print("  種類別: " + "、".join(f"{k} {v}" for k, v in s["種類別"].items()))
    print("業務別の結果:")
    for j in r["jobs"]:
        nums = "、".join(f"{k} {v}" for k, v in j["summary"].items() if isinstance(v, int) and k not in ("照合値",))
        print(f"  {j['task']} {j['name']}: {j['status_label']}  {nums}{('  ' + j['error']) if j.get('error') else ''}")
    for n in r.get("notes", []):
        print(f"  ! {n['source']}: {n['message']}")
    print(f"要確認 {len(r['review'])} 件（画面または 要確認一覧.csv で確認）")
    for x in r["review"][:15]:
        print(f"  {x['task']:<4} [{x['status']}] {x['source']}{(' → ' + x['target']) if x['target'] else ''}  {x['message']}")
    if len(r["review"]) > 15:
        print(f"  …ほか {len(r['review']) - 15} 件")
    if r["mode"] == "preview":
        conf = ",".join(f"{k}={v}" for k, v in r["fingerprints"].items())
        print()
        print(f"確定して実行するには: python -m fileflow intake {' '.join(r.get('paths', [])) or '<同じパス>'} --run --confirm {conf}")
    if r.get("output_dir"):
        print()
        print(f"出力先: {r['output_dir']}")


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
    p_in = sub.add_parser("intake", help="受付: フォルダ・ファイルをまとめて取り込み、形式ごとに振り分けて全業務を実行")
    p_in.add_argument("paths", nargs="+", help="受付フォルダ・ファイル（複数可）")
    p_in.add_argument("--run", action="store_true", help="確定して実行（改名・移動と結果の保存）。省略時はプレビュー")
    p_in.add_argument("--confirm", help="プレビューで表示された照合値（--run のとき必須）")
    p_in.add_argument("--on-conflict", dest="on_conflict", choices=["skip", "suffix"])
    p_in.add_argument("--max-age-days", dest="max_age_days")
    p_in.add_argument("--as-of", dest="as_of")
    p_in.add_argument("--json", action="store_true")
    p_det = sub.add_parser("classify", help="受付フォルダの振り分け結果だけを表示（何も実行しない）")
    p_det.add_argument("paths", nargs="+")
    p_kit = sub.add_parser("kit", help="時間計測用のキット（入力データ・手順書・記録用紙）を作る")
    p_kit.add_argument("--dest", help="作成先（既定: デスクトップの「計測キット」）")
    p_kit.add_argument("--reset", action="store_true", help="入力データだけを初期状態に戻す（計測記録は残す）")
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
    if args.cmd == "classify":
        for e in classify(args.paths):
            print(f"{e.kind:<10} {'・'.join(e.tasks):<8} {e.rel}{'  （' + e.reason + '）' if e.reason else ''}")
        return 0
    if args.cmd == "intake":
        settings = {k: getattr(args, k) for k in ("on_conflict", "max_age_days", "as_of") if getattr(args, k)}
        confirm = None
        if args.confirm:  # 「intake=..,B08=..,B56=..」形式（JSON も可）
            if args.confirm.startswith("{"):
                confirm = json.loads(args.confirm)
            else:
                confirm = dict(x.split("=", 1) for x in args.confirm.split(","))
        try:
            r = run_intake(runner, args.paths, "run" if args.run else "preview", settings, confirm)
        except RunError as e:
            print(f"[受付 {e.run_id}] エラー: {e.cause}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0
        _print_intake(r)
        return 0 if r["status"] in ("success", "review") else 1
    if args.cmd == "kit":
        from .samples import make_kit
        try:
            kit = make_kit(args.dest, reset=args.reset)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        print(("入力データを初期状態に戻しました: " if args.reset else "計測キットを作りました: ") + str(kit))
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
