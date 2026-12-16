"""計測記録から PR 用の比較表を作る。

計測記録CSVの列: 業務ID, 区分, 回, 秒, 計測日, 計測者, 条件メモ
  区分: 現行（現行手順の再測定）／導入後／初回設定／異常系
月間削減見込み（時間） = (CSVの現行平均秒 − 導入後の平均秒) × CSVの月間実施回数 ÷ 3,600
"""
from __future__ import annotations

import os
from statistics import mean

from .util import col, nfkc, read_csv

# 業務一覧.csv の該当行（AGENTS.md の表と同じ値）
BASELINE = {
    "B08": ("書類ファイル名の整理", "書類30件", 60, 420),
    "B15": ("入稿素材の不足チェック", "案件50行", 40, 480),
    "B17": ("最新版データの抽出", "版管理台帳1式", 30, 660),
    "B30": ("配送伝票の添付漏れ検査", "配送50行", 20, 360),
    "B51": ("受信メールから注文受付台帳を作成", "メール20通", 40, 1080),
    "B55": ("検品機ログから不良明細作成", "ログ80行", 40, 900),
    "B56": ("配送伝票のリネームと仕分け", "伝票ファイル20個", 40, 660),
    "B59": ("ストレージ空き容量の監視一覧", "端末60台・監視データ一式", 20, 660),
    "B60": ("バックアップの最終成功日確認", "バックアップログ60行", 20, 480),
}


def monthly_saving_hours(task_id: str, after_avg_sec: float) -> float:
    _, _, count, base = BASELINE[task_id]
    return (base - after_avg_sec) * count / 3600


KINDS = ["現行", "導入後", "初回設定", "異常系"]
INTAKE_ID = "受付"   # 受付（9業務の一括処理）は業務別とは別に記録する


def collect(path: str) -> dict[tuple[str, str], list[float]]:
    rec: dict[tuple[str, str], list[float]] = {}
    if not os.path.exists(path):
        return rec
    for r in read_csv(path):
        tid = nfkc(col(r, "業務ID")).upper()
        tid = INTAKE_ID if tid in (INTAKE_ID, "INTAKE") else tid
        kind = nfkc(col(r, "区分"))
        sec = nfkc(col(r, "秒"))
        if (tid in BASELINE or tid == INTAKE_ID) and sec:
            try:
                rec.setdefault((tid, kind), []).append(float(sec))
            except ValueError:
                continue
    return rec


def table(path: str) -> dict:
    """PR の比較表と同じ内容を構造化して返す（画面表示用）。"""
    rec = collect(path)
    rows, total = [], 0.0
    for tid, (name, unit, count, base) in BASELINE.items():
        cur, aft = rec.get((tid, "現行"), []), rec.get((tid, "導入後"), [])
        h = monthly_saving_hours(tid, mean(aft)) if aft else None
        total += h or 0
        rows.append({"task": tid, "name": name, "unit": unit, "monthly_count": count, "baseline": base,
                     "current": cur, "current_avg": round(mean(cur), 1) if cur else None,
                     "after": aft, "after_avg": round(mean(aft), 1) if aft else None,
                     "saving_hours": round(h, 2) if h is not None else None,
                     "setup": rec.get((tid, "初回設定"), []), "abnormal": rec.get((tid, "異常系"), [])})
    intake = {k: rec.get((INTAKE_ID, k), []) for k in KINDS}
    return {"rows": rows, "total_saving_hours": round(total, 2), "intake": intake,
            "baseline_monthly_hours": round(sum(b[2] * b[3] for b in BASELINE.values()) / 3600, 1)}


def report(path: str) -> str:
    t = table(path)
    fmt = lambda xs: f"{mean(xs):.0f}（{len(xs)}回: {', '.join(f'{x:g}' for x in xs)}）" if xs else "未計測"
    lines = ["| 業務ID | サンプル・計測回数 | CSV現行（秒/回） | 現行再測定（秒/回） | 導入後（秒/回） | 月間削減見込み（時間） | 照合結果・備考 |",
             "|---|---|---:|---:|---:|---:|---|"]
    for r in t["rows"]:
        n = f"{r['unit']}・現行{len(r['current'])}回/導入後{len(r['after'])}回"
        save = f"{r['saving_hours']:.1f}" if r["saving_hours"] is not None else "—"
        lines.append(f"| {r['task']} | {n} | {r['baseline']} | {fmt(r['current'])} | {fmt(r['after'])} | {save} | |")
    lines.append(f"\n計測済み業務の月間削減見込み合計: {t['total_saving_hours']:.1f} 時間（対象業務の現行合計 月{t['baseline_monthly_hours']}時間）")
    if any(t["intake"].values()):
        lines.append("\n受付（9業務の一括処理）: " + "、".join(f"{k} {fmt(v)}" for k, v in t["intake"].items() if v))
    for kind, key in (("初回設定", "setup"), ("異常系", "abnormal")):
        xs = [f"{r['task']} {mean(r[key]):.0f}秒" for r in t["rows"] if r[key]]
        if xs:
            lines.append(f"- {kind}（別欄）: " + ", ".join(xs))
    return "\n".join(lines)
