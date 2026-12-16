"""B60 バックアップの最終成功日確認。

ログ1行から「日時」「対象」「結果」を読み取る。書式の揺れに対応する:
    2026-12-01 02:00:05 [INFO] job=FS01-daily target=FS01 status=SUCCESS
    2026/12/01 03:10:00,FS02,バックアップ完了
    2026-12-01T01:00:00 DB01 backup FAILED: disk full
対象は target=/host= の値、なければ対象一覧の対象IDを行内から探す。
結果は成功語（SUCCESS/COMPLETED/OK/成功/完了/正常終了）と失敗語（FAIL/ERROR/ABORT/失敗/異常終了/エラー）で判定し、
開始行（START/開始）は実行記録として数えない。警告（WARNING/警告）は成功に数えない。

判定（基準日は省略時ログ内の最新日付）:
  正常      … 最終成功日が基準日から許容日数以内
  直近失敗  … 最終成功は許容内だが、それより後に失敗している
  期限超過  … 最終成功日が許容日数より古い
  失敗のみ  … 記録はあるが成功が一度もない
  記録なし  … ログに対象の記録がない
"""
from __future__ import annotations

import re
from pathlib import Path

from ..util import col, fmt_dt, nfkc, parse_datetime, read_csv, read_text
from .base import ERROR, OK, WARN, Item, Param, Result, Table, Task

TS_RE = re.compile(r"^\[?(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?)\]?")
KV_TARGET = re.compile(r"\b(?:target|host|server|対象)\s*[=:]\s*([A-Za-z0-9_\-.]+)", re.I)
SUCCESS = re.compile(r"\b(SUCCESS|SUCCEEDED|COMPLETED|OK)\b|成功|完了|正常終了", re.I)
FAILURE = re.compile(r"\b(FAIL|FAILED|FAILURE|ERROR|ABORTED|ABORT)\b|失敗|異常終了|エラー|中断", re.I)
WARNING = re.compile(r"\b(WARNING|WARN)\b|警告", re.I)
START = re.compile(r"\b(START|STARTED|BEGIN)\b|開始", re.I)
LOG_EXTS = {".log", ".txt", ".csv"}


def classify(rest: str) -> str:
    status = re.search(r"\bstatus\s*[=:]\s*(\S+)", rest, re.I)
    target = status.group(1) if status else rest
    if FAILURE.search(target):
        return "失敗"
    if WARNING.search(target):
        return "警告"
    if SUCCESS.search(target):
        return "成功"
    if START.search(target):
        return "開始"
    return ""


class BackupStatusTask(Task):
    id = "B60"
    name = "バックアップの最終成功日確認"
    unit = "バックアップログ60行"
    description = "バックアップログから対象ごとの最終成功日を抽出し、期限超過・失敗のみ・記録なしを示す。"
    input_formats = "対象一覧CSV（対象ID, 対象名, 許容日数[任意]）／バックアップログ（ファイルまたはフォルダ）"
    params = [
        Param("targets", "対象一覧CSV", "file"),
        Param("log", "バックアップログ（ファイルまたはフォルダ）", "path"),
        Param("max_age_days", "許容日数（既定）", "number", required=False, default=1,
              help="最終成功日が基準日からこの日数より前なら期限超過。対象一覧の許容日数が優先"),
        Param("as_of", "基準日", "text", required=False, help="省略時はログ内の最新日付"),
    ]

    def analyze(self, params: dict) -> Result:
        default_age = int(float(params["max_age_days"]))
        targets = {}
        for r in read_csv(params["targets"]):
            tid = nfkc(col(r, "対象ID", "ホスト名", "target")).upper()
            if tid:
                age = col(r, "許容日数", "max_age_days")
                targets[tid] = {"name": col(r, "対象名", "name"), "age": int(nfkc(age)) if nfkc(age).isdigit() else default_age}
        id_pattern = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(t) for t in sorted(targets, key=len, reverse=True)) + r")(?![A-Za-z0-9])", re.I) \
            if targets else None
        src = Path(params["log"])
        files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in LOG_EXTS) if src.is_dir() else [src]
        events: dict[str, list[dict]] = {}
        invalid, items = [], []
        unknown: dict[str, int] = {}
        n_lines = 0
        max_ts = None
        for f in files:
            text, _ = read_text(f)
            for no, raw in enumerate(text.splitlines(), 1):
                line = nfkc(raw)
                if not line or line.startswith("#"):
                    continue
                n_lines += 1
                m = TS_RE.match(line)
                ts = parse_datetime(m.group(1)) if m else None
                if ts is None:
                    invalid.append([f.name, no, raw, "日時を読めません"])
                    continue
                rest = line[m.end():]
                kv = KV_TARGET.search(rest)
                tid = ""
                if kv:
                    tid = kv.group(1).upper()
                elif id_pattern and (im := id_pattern.search(rest)):
                    tid = im.group(1).upper()
                status = classify(rest)
                if not tid:
                    invalid.append([f.name, no, raw, "対象を特定できません"])
                    continue
                if not status:
                    invalid.append([f.name, no, raw, "結果（成功・失敗）を読み取れません"])
                    continue
                if tid not in targets:
                    unknown[tid] = unknown.get(tid, 0) + 1
                    continue
                max_ts = max(max_ts, ts) if max_ts else ts
                if status != "開始":
                    events.setdefault(tid, []).append({"ts": ts, "status": status, "where": f"{f.name}:{no}", "raw": raw})
        if params.get("as_of"):
            as_of = parse_datetime(params["as_of"])
            if as_of is None:
                raise ValueError(f"基準日を読めません: {params['as_of']}")
        else:
            as_of = max_ts
        as_of_date = as_of.date() if as_of else None

        rows = []
        counts = {"正常": 0, "直近失敗": 0, "期限超過": 0, "失敗のみ": 0, "記録なし": 0}
        for tid, t in targets.items():
            evs = sorted(events.get(tid, []), key=lambda e: e["ts"])
            succ = [e for e in evs if e["status"] == "成功"]
            fails = [e for e in evs if e["status"] == "失敗"]
            last = evs[-1] if evs else None
            last_ok = succ[-1] if succ else None
            notes, days = [], ""
            if not evs:
                verdict, level = "記録なし", ERROR
                notes.append("ログに記録がありません")
            elif not last_ok:
                verdict, level = "失敗のみ", ERROR
                notes.append(f"失敗 {len(fails)} 回・成功なし")
            else:
                days = (as_of_date - last_ok["ts"].date()).days
                if days > t["age"]:
                    verdict, level = "期限超過", ERROR
                    notes.append(f"最終成功から {days} 日（許容 {t['age']} 日）")
                elif last["status"] != "成功":
                    verdict, level = "直近失敗", WARN
                    notes.append(f"最終成功後に{last['status']}（{fmt_dt(last['ts'])}）")
                else:
                    verdict, level = "正常", OK
            counts[verdict] += 1
            rows.append([tid, t["name"], fmt_dt(last_ok["ts"]) if last_ok else "", days,
                         fmt_dt(last["ts"]) if last else "", last["status"] if last else "", len(succ), len(fails),
                         t["age"], verdict, "／".join(notes)])
            items.append(Item(level, verdict, tid, t["name"],
                              (f"最終成功 {fmt_dt(last_ok['ts'])}／" if last_ok else "") + "／".join(notes)))
        for tid, n in sorted(unknown.items()):
            items.append(Item(WARN, "未登録の対象", tid, "", f"対象一覧にない対象の記録が {n} 行"))
        for r in invalid:
            items.append(Item(WARN, "不正行", f"{r[0]}:{r[1]}", "", f"{r[3]}｜{r[2]}"))
        summary = {"業務": f"{self.id} {self.name}", "対象数": len(targets), "ログ行数": n_lines,
                   "基準日": as_of_date.isoformat() if as_of_date else "", **counts,
                   "未登録の対象": len(unknown), "不正行": len(invalid)}
        return Result(summary=summary, items=items, tables=[
            Table("最終成功日一覧", ["対象ID", "対象名", "最終成功日時", "経過日数", "最終実行日時", "最終結果", "成功回数", "失敗回数", "許容日数", "判定", "備考"], rows),
            Table("不正ログ行", ["ログファイル", "行番号", "内容", "理由"], invalid),
        ])


TASK = BackupStatusTask()
