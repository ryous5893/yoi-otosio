"""計測記録から PR 用の比較表を作る。

計測記録CSVの列: 業務ID, 区分, 回, 秒, 計測日, 計測者, 条件メモ
  区分: 現行（現行手順の再測定）／導入後／初回設定／異常系
月間削減見込み（時間） = (CSVの現行平均秒 − 導入後の平均秒) × CSVの月間実施回数 ÷ 3,600
"""
from __future__ import annotations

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


def report(path: str) -> str:
    rows = read_csv(path)
    rec: dict[tuple[str, str], list[float]] = {}
    for r in rows:
        tid = nfkc(col(r, "業務ID")).upper()
        kind = nfkc(col(r, "区分"))
        sec = col(r, "秒")
        if tid in BASELINE and sec:
            rec.setdefault((tid, kind), []).append(float(nfkc(sec)))
    lines = ["| 業務ID | サンプル・計測回数 | CSV現行（秒/回） | 現行再測定（秒/回） | 導入後（秒/回） | 月間削減見込み（時間） | 照合結果・備考 |",
             "|---|---|---:|---:|---:|---:|---|"]
    total = 0.0
    for tid, (name, unit, count, base) in BASELINE.items():
        cur = rec.get((tid, "現行"), [])
        aft = rec.get((tid, "導入後"), [])
        cur_s = f"{mean(cur):.0f}（{len(cur)}回: {', '.join(f'{x:g}' for x in cur)}）" if cur else "未計測"
        aft_s = f"{mean(aft):.0f}（{len(aft)}回: {', '.join(f'{x:g}' for x in aft)}）" if aft else "未計測"
        if aft:
            h = monthly_saving_hours(tid, mean(aft))
            total += h
            save_s = f"{h:.1f}"
        else:
            save_s = "—"
        n = f"{unit}・現行{len(cur)}回/導入後{len(aft)}回"
        lines.append(f"| {tid} | {n} | {base} | {cur_s} | {aft_s} | {save_s} | |")
    lines.append(f"\n計測済み業務の月間削減見込み合計: {total:.1f} 時間")
    extra = sorted({k for (_, k) in rec} - {"現行", "導入後"})
    for k in extra:
        lines.append(f"- {k}: " + ", ".join(f"{t} {mean(v):.0f}秒" for (t, kk), v in sorted(rec.items()) if kk == k))
    return "\n".join(lines)
