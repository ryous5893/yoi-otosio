"""B55 検品機ログから不良明細を作成する。

ログ形式（カンマまたはタブ区切り、1行1検品）:
    日時,ライン,ロット,シリアル,判定(OK/NG),不良コード,件数
例: 2026-12-01 09:00:12,L1,LOT1201A,SN000123,NG,D02,2

不正行として除外するもの: 項目数不足・過多、日時不正、判定値不正、NGなのに不良コード空、未定義の不良コード、
件数が正の整数でない、OKなのに不良コードあり、完全に同じ内容の重複行。
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from ..util import col, fmt_dt, nfkc, parse_datetime, read_csv, read_text
from .base import ERROR, OK, WARN, Item, Param, Result, Table, Task

DEFAULT_CODES = {"D01": "傷", "D02": "汚れ", "D03": "寸法不良", "D04": "欠け", "D05": "異物混入", "D06": "印字不良"}
LOG_EXTS = {".log", ".txt", ".csv", ".tsv"}


def load_codes(path: str | None) -> dict[str, str]:
    if not path:
        return DEFAULT_CODES
    return {nfkc(col(r, "コード", "不良コード", "code")).upper(): col(r, "不良種別", "名称", "name") for r in read_csv(path)}


class InspectionLogTask(Task):
    id = "B55"
    name = "検品機ログから不良明細作成"
    unit = "ログ80行"
    description = "検品機ログからNG行を不良明細にし、ロット別・不良種別別に集計する。不正な行は理由つきで分ける。"
    input_formats = "ログファイル（またはフォルダ内の .log/.txt/.csv）: 日時,ライン,ロット,シリアル,判定,不良コード,件数"
    params = [
        Param("log", "検品ログ（ファイルまたはフォルダ）", "path"),
        Param("codes", "不良コード表CSV", "file", required=False, help="コード, 不良種別。省略時は既定のD01〜D06"),
    ]

    def analyze(self, params: dict) -> Result:
        codes = load_codes(params.get("codes"))
        src = Path(params["log"])
        files = sorted(p for p in src.iterdir() if p.is_file() and p.suffix.lower() in LOG_EXTS) if src.is_dir() else [src]
        detail, invalid, items = [], [], []
        seen: dict[tuple, str] = {}
        stats = Counter()
        for f in files:
            text, _ = read_text(f)
            for no, raw in enumerate(text.splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                sep = "\t" if "\t" in line else ","
                fields = [nfkc(x) for x in line.split(sep)]
                if no == 1 and parse_datetime(fields[0]) is None and any(h in fields[0] for h in ("日時", "時刻", "time", "date")):
                    continue  # 見出し行
                stats["行数"] += 1
                where = f"{f.name}:{no}"
                reason = self._validate(fields, codes)
                if reason:
                    invalid.append([f.name, no, raw, reason])
                    items.append(Item(ERROR, "不正行", where, "", f"{reason}｜{raw}"))
                    stats["不正行"] += 1
                    continue
                ts, line_id, lot, serial, judge, code, cnt = fields
                key = (ts, line_id, lot, serial, judge.upper(), code.upper(), cnt)
                if key in seen:
                    invalid.append([f.name, no, raw, f"重複行（{seen[key]} と同一）"])
                    items.append(Item(WARN, "重複行", where, "", f"{seen[key]} と同じ内容のため集計から除外"))
                    stats["重複行"] += 1
                    continue
                seen[key] = where
                if judge.upper() == "OK":
                    stats["OK行"] += 1
                    continue
                stats["NG行"] += 1
                code = code.upper()
                n = int(cnt)
                stats["不良件数"] += n
                detail.append([fmt_dt(parse_datetime(ts)), line_id, lot, serial, code, codes[code], n, f.name, no])
        by_lot = Counter()
        by_type = Counter()
        for r in detail:
            by_lot[(r[2], r[5])] += r[6]
            by_type[r[5]] += r[6]
        agg_rows = [[lot, kind, n] for (lot, kind), n in sorted(by_lot.items())]
        type_rows = [[c, codes[c], by_type.get(codes[c], 0)] for c in codes]
        if detail:
            items.insert(0, Item(OK, "不良明細作成", ", ".join(f.name for f in files), "",
                                 f"NG {stats['NG行']} 行／不良 {stats['不良件数']} 件"))
        summary = {"業務": f"{self.id} {self.name}", "ログファイル数": len(files), "ログ行数": stats["行数"],
                   "OK行": stats["OK行"], "NG行": stats["NG行"], "不良件数合計": stats["不良件数"],
                   "不正行": stats["不正行"], "重複行": stats["重複行"],
                   "不良種別別": {k: v for k, v in by_type.items()}}
        return Result(summary=summary, items=items, tables=[
            Table("不良明細", ["日時", "ライン", "ロット", "シリアル", "不良コード", "不良種別", "件数", "ログファイル", "行番号"], detail),
            Table("不良集計_ロット別", ["ロット", "不良種別", "件数"], agg_rows),
            Table("不良集計_種別別", ["不良コード", "不良種別", "件数"], type_rows),
            Table("不正ログ行", ["ログファイル", "行番号", "内容", "理由"], invalid),
        ])

    @staticmethod
    def _validate(fields: list[str], codes: dict) -> str:
        if len(fields) != 7:
            return f"項目数が {len(fields)} 個です（7個必要）"
        ts, line_id, lot, serial, judge, code, cnt = fields
        if parse_datetime(ts) is None:
            return f"日時を読めません（{ts or '空'}）"
        if not lot or not serial:
            return "ロットまたはシリアルが空です"
        j = judge.upper()
        if j not in ("OK", "NG"):
            return f"判定値が不正です（{judge or '空'}）"
        if j == "OK":
            if code:
                return "OKなのに不良コードがあります"
            if cnt not in ("", "0"):
                return "OKなのに件数があります"
            return ""
        if not code:
            return "NGなのに不良コードが空です"
        if code.upper() not in codes:
            return f"未定義の不良コードです（{code}）"
        if not cnt.isdigit() or int(cnt) <= 0:
            return f"件数が正の整数ではありません（{cnt or '空'}）"
        return ""


TASK = InspectionLogTask()
