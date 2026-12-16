"""B59 ストレージ空き容量の監視一覧。

- 端末一覧（全台）と監視データ（端末×ドライブの容量）を突合する。
- 容量は単位付き文字列（"120GB", "0.5 TB", "512000 MB", "95.3GiB", "1.2T"）を読み取る。
  KB/MB/GB/TB は Windows の表示に合わせて 1024 倍で換算する（KiB 等も同じ扱い）。
  単位のない数値は、列名に単位があれば（例:「空き容量(GB)」）それを使い、無ければ単位不明として扱う。
- 判定: 空き率 < 危険閾値 または 空き容量 < 危険容量 → 危険／空き率 < 注意閾値 → 注意／それ以外 → 正常。
  端末一覧に端末別の閾値があればそちらを優先する。
- 同じ端末・ドライブの記録が複数あれば最新の取得日時を使う。基準日時から一定時間以上古い記録は「取得遅延」。
- 端末一覧にあって有効な記録がない端末は「未取得」、監視データにだけある端末は「未登録端末」として示す。
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from ..util import col, fmt_dt, nfkc, parse_datetime, read_csv
from .base import ERROR, OK, WARN, Item, Param, Result, Table, Task

PREFIX = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4, "P": 1024 ** 5}
SIZE_RE = re.compile(r"^([0-9][0-9,]*(?:\.\d+)?)([KMGTP]?)(I?B)?$")
FAIL_WORDS = {"N/A", "NA", "-", "--", "取得失敗", "TIMEOUT", "ERROR", "エラー", "不明", "NULL"}
GB = 1024 ** 3


def header_unit(name: str) -> str | None:
    """列名「空き容量(GB)」の単位接頭辞を返す（"G"）。バイトなら ""、単位なしなら None。"""
    m = re.search(r"\(\s*([KMGTP]?)I?B\s*\)", nfkc(name), re.I)
    return m.group(1).upper() if m else None


def parse_size(value: str, default_prefix: str | None = None) -> tuple[float | None, str]:
    """(バイト数, エラー理由) を返す。"""
    s = nfkc(value).upper().replace(" ", "")
    if not s:
        return None, "値が空です"
    if s in FAIL_WORDS:
        return None, f"取得失敗（{value}）"
    m = SIZE_RE.match(s)
    if not m:
        return None, f"容量を読めません（{value}）"
    num, prefix, suffix = float(m.group(1).replace(",", "")), m.group(2), m.group(3)
    if not prefix and not suffix:
        if default_prefix is None:
            return None, f"単位がありません（{value}）"
        prefix = default_prefix
    return num * PREFIX[prefix], ""


def gb(v: float | None) -> str:
    return "" if v is None else f"{v / GB:.1f}"


def _float(s, default):
    try:
        return float(nfkc(s)) if nfkc(s) else default
    except ValueError:
        return default


class StorageMonitorTask(Task):
    id = "B59"
    name = "ストレージ空き容量の監視一覧"
    unit = "端末60台・監視データ一式"
    description = "端末別の空き容量を単位をそろえて一覧化し、閾値で判定する。取得できていない端末を示す。"
    input_formats = ("端末一覧CSV（端末ID, 端末名, 設置場所, 注意閾値%, 危険閾値%[任意]）／"
                     "監視データCSV またはCSVの入ったフォルダ（端末ID, 取得日時, ドライブ, 総容量, 空き容量）")
    params = [
        Param("terminals", "端末一覧CSV", "file"),
        Param("monitor", "監視データ（CSVまたはフォルダ）", "path"),
        Param("warn_pct", "注意閾値（空き率%未満）", "number", required=False, default=20),
        Param("crit_pct", "危険閾値（空き率%未満）", "number", required=False, default=10),
        Param("crit_gb", "危険閾値（空きGB未満）", "number", required=False, default=5),
        Param("stale_hours", "取得遅延とみなす時間", "number", required=False, default=24),
        Param("as_of", "基準日時", "text", required=False,
              help="取得遅延の判定基準。省略時は監視データ内の最新取得日時"),
    ]

    def analyze(self, params: dict) -> Result:
        warn_pct, crit_pct = float(params["warn_pct"]), float(params["crit_pct"])
        crit_gb, stale_h = float(params["crit_gb"]), float(params["stale_hours"])
        terms = {}
        for r in read_csv(params["terminals"]):
            tid = nfkc(col(r, "端末ID", "ホスト名", "host")).upper()
            if tid:
                terms[tid] = {"name": col(r, "端末名", "name"), "place": col(r, "設置場所", "部署", "location"),
                              "warn": _float(col(r, "注意閾値%", "注意閾値"), warn_pct),
                              "crit": _float(col(r, "危険閾値%", "危険閾値"), crit_pct)}
        src = Path(params["monitor"])
        files = sorted(src.glob("*.csv")) if src.is_dir() else [src]
        latest: dict[tuple[str, str], dict] = {}
        bad_rows, items = [], []
        failed: dict[str, list[str]] = {}
        unknown: dict[str, int] = {}
        max_ts = None
        for f in files:
            rows = read_csv(f)
            hdr = list(rows[0].keys()) if rows else []
            total_col = next((h for h in hdr if h.startswith("総容量") or h.lower().startswith("total")), "総容量")
            free_col = next((h for h in hdr if h.startswith("空き容量") or h.lower().startswith("free")), "空き容量")
            for r in rows:
                where = f"{f.name}:{r.line_no}"
                tid = nfkc(col(r, "端末ID", "ホスト名", "host")).upper()
                drive = nfkc(col(r, "ドライブ", "drive")).upper() or "-"
                ts = parse_datetime(col(r, "取得日時", "timestamp"))
                total, e1 = parse_size(r.get(total_col, ""), header_unit(total_col))
                free, e2 = parse_size(r.get(free_col, ""), header_unit(free_col))
                reason = ""
                if not tid:
                    reason = "端末IDが空です"
                elif ts is None:
                    reason = f"取得日時を読めません（{col(r, '取得日時', 'timestamp') or '空'}）"
                elif e1 or e2:
                    reason = "／".join(x for x in (e1 and f"総容量: {e1}", e2 and f"空き容量: {e2}") if x)
                elif total <= 0:
                    reason = "総容量が0以下です"
                elif free > total:
                    reason = "空き容量が総容量を超えています"
                if tid and tid not in terms:
                    unknown[tid] = unknown.get(tid, 0) + 1
                if reason:
                    bad_rows.append([f.name, r.line_no, tid, drive, r.get(total_col, ""), r.get(free_col, ""), reason])
                    if tid:
                        failed.setdefault(tid, []).append(f"{drive} {reason}")
                    continue
                max_ts = max(max_ts, ts) if max_ts else ts
                key = (tid, drive)
                if key not in latest or ts > latest[key]["ts"]:
                    latest[key] = {"tid": tid, "drive": drive, "ts": ts, "total": total, "free": free, "where": where}
        as_of = parse_datetime(params["as_of"]) if params.get("as_of") else max_ts
        if params.get("as_of") and as_of is None:
            raise ValueError(f"基準日時を読めません: {params['as_of']}")

        rank = {"危険": 0, "注意": 1, "取得遅延": 2, "正常": 3}
        list_rows, missing_rows = [], []
        counts = {"正常": 0, "注意": 0, "危険": 0, "取得遅延": 0, "未取得": 0, "未登録端末": len(unknown)}
        for tid, t in terms.items():
            recs = [v for (k, _), v in latest.items() if k == tid]
            if not recs:
                why = "／".join(failed.get(tid, [])) or "監視データに記録がありません"
                missing_rows.append([tid, t["name"], t["place"], why])
                items.append(Item(ERROR, "未取得", tid, t["name"], why))
                counts["未取得"] += 1
                continue
            for rec in sorted(recs, key=lambda x: x["drive"]):
                pct = rec["free"] / rec["total"] * 100
                notes = []
                if pct < t["crit"] or rec["free"] < crit_gb * GB:
                    verdict, level = "危険", ERROR
                    notes.append(f"空き {pct:.1f}%（危険 {t['crit']:g}% 未満または {crit_gb:g}GB 未満）")
                elif pct < t["warn"]:
                    verdict, level = "注意", WARN
                    notes.append(f"空き {pct:.1f}%（注意 {t['warn']:g}% 未満）")
                else:
                    verdict, level = "正常", OK
                age_h = (as_of - rec["ts"]).total_seconds() / 3600 if as_of else 0
                if age_h > stale_h:
                    notes.append(f"最終取得から {age_h:.0f} 時間経過")
                    if verdict == "正常":
                        verdict, level = "取得遅延", WARN
                if tid in failed:
                    notes.append("同端末で不正な記録あり: " + "／".join(failed[tid]))
                counts[verdict] += 1
                list_rows.append([tid, t["name"], t["place"], rec["drive"], gb(rec["total"]), gb(rec["free"]),
                                  f"{pct:.1f}", verdict, fmt_dt(rec["ts"]), "／".join(notes)])
                items.append(Item(level, verdict, f"{tid} {rec['drive']}", t["name"], "／".join(notes)))
        list_rows.sort(key=lambda r: (rank[r[7]], float(r[6]), r[0]))
        for tid, n in sorted(unknown.items()):
            items.append(Item(WARN, "未登録端末", tid, "", f"端末一覧にない端末の記録が {n} 件"))
        summary = {"業務": f"{self.id} {self.name}", "端末数": len(terms), "監視ファイル数": len(files),
                   "基準日時": fmt_dt(as_of), **counts, "不正データ行": len(bad_rows),
                   "閾値": f"注意<{warn_pct:g}% / 危険<{crit_pct:g}% または <{crit_gb:g}GB / 遅延>{stale_h:g}h"}
        return Result(summary=summary, items=items, tables=[
            Table("空き容量一覧", ["端末ID", "端末名", "設置場所", "ドライブ", "総容量(GB)", "空き容量(GB)", "空き率(%)", "判定", "取得日時", "備考"], list_rows),
            Table("未取得端末", ["端末ID", "端末名", "設置場所", "理由"], missing_rows),
            Table("不正データ", ["ファイル", "行番号", "端末ID", "ドライブ", "総容量", "空き容量", "理由"], bad_rows),
        ])


TASK = StorageMonitorTask()
