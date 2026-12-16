"""B30 配送伝票の添付漏れ検査: 配送レコードと伝票ファイルの対応を照合する。

伝票ファイル名から「出荷番号（配送レコードに存在するもの）」と「送り状番号（10〜14桁）」を読み取り、
- 出荷番号・送り状番号とも一致 → 添付済
- 一方だけ一致 → 誤紐付け（ファイル名の番号がレコードと食い違う）
- 該当なし → 未添付 / 対応レコードなし
とする。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from ..util import col, nfkc, read_csv
from .base import ERROR, OK, SKIP, WARN, Item, Param, Result, Table, Task

SLIP_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}


def digits_only(s: str) -> str:
    return re.sub(r"\D", "", nfkc(s))


def list_slips(path) -> list[str]:
    if isinstance(path, (list, tuple)):  # 受付で振り分けられたファイルの一覧
        return sorted(Path(v).name for v in path)
    p = Path(path)
    if p.is_dir():
        return sorted(f.name for f in p.iterdir() if f.is_file() and f.suffix.lower() in SLIP_EXTS)
    return [col(r, "ファイル名", "file") for r in read_csv(p) if col(r, "ファイル名", "file")]


class SlipAttachmentTask(Task):
    id = "B30"
    name = "配送伝票の添付漏れ検査"
    unit = "配送50行"
    description = "配送レコードごとに伝票ファイルの有無と番号の一致を確認し、未添付・誤紐付け・重複を示す。"
    input_formats = ("配送レコードCSV（出荷番号, 注文番号, 配送業者, 送り状番号, 出荷日）／"
                     "伝票: フォルダ、またはファイル名一覧CSV。ファイル名例: SH20261201-001_123456789012.pdf")
    params = [
        Param("shipments", "配送レコードCSV", "file"),
        Param("slips", "伝票フォルダまたは一覧CSV", "path"),
    ]

    def analyze(self, params: dict) -> Result:
        records = read_csv(params["shipments"])
        slips = list_slips(params["slips"])
        recs = []
        for r in records:
            recs.append({"id": nfkc(col(r, "出荷番号", "配送ID", "shipment_id")),
                         "order": col(r, "注文番号", "order_no"), "carrier": col(r, "配送業者", "carrier"),
                         "tracking": digits_only(col(r, "送り状番号", "伝票番号", "tracking_no")),
                         "date": col(r, "出荷日", "ship_date"), "line": r.line_no})
        ids = sorted({x["id"] for x in recs if x["id"]}, key=len, reverse=True)
        by_tracking: dict[str, list[dict]] = {}
        for x in recs:
            if x["tracking"]:
                by_tracking.setdefault(x["tracking"], []).append(x)

        parsed = []
        for name in slips:
            stem = nfkc(os.path.splitext(name)[0])
            sid = next((i for i in ids if re.search(rf"(?<![A-Za-z0-9]){re.escape(i)}(?![A-Za-z0-9])", stem, re.I)), "")
            rest = re.sub(re.escape(sid), " ", stem, flags=re.I) if sid else stem
            # 送り状番号は「数字とハイフンだけの区切り」から読む（出荷番号などの一部は拾わない）
            tokens = [t for t in re.split(r"[_\s()\[\]]+", rest) if re.fullmatch(r"\d[\d\-]*\d", t)]
            nums = sorted({t.replace("-", "") for t in tokens if 10 <= len(t.replace("-", "")) <= 14})
            parsed.append({"name": name, "sid": sid, "tracking": nums[0] if len(nums) == 1 else "",
                           "ambiguous": len(nums) > 1, "used": False, "state": "", "note": ""})

        items, rec_rows = [], []
        counts = {"添付済": 0, "未添付": 0, "誤紐付け": 0, "重複添付": 0, "送り状番号未登録": 0, "レコード不備": 0}
        seen_ids = set()
        for x in recs:
            if not x["id"]:
                counts["レコード不備"] += 1
                items.append(Item(ERROR, "レコード不備", f"配送レコード:{x['line']}", "", "出荷番号が空です"))
                rec_rows.append(["", x["order"], x["carrier"], x["tracking"], x["date"], "", "レコード不備", "出荷番号が空です"])
                continue
            notes = []
            if x["id"] in seen_ids:
                notes.append("出荷番号がレコード内で重複")
            seen_ids.add(x["id"])
            if x["tracking"] and len(by_tracking.get(x["tracking"], [])) > 1:
                notes.append("送り状番号がレコード内で重複")
            # 出荷番号のない伝票（例: B56 で「日付_業者_送り状番号」に整理済み）は送り状番号だけで照合する
            correct = [p for p in parsed if x["tracking"] and p["tracking"] == x["tracking"] and p["sid"] in (x["id"], "")]
            wrong_track = [p for p in parsed if p["sid"] == x["id"] and p not in correct]
            wrong_id = [p for p in parsed if x["tracking"] and p["tracking"] == x["tracking"] and p["sid"] not in (x["id"], "")]
            for p in correct:
                p["used"] = True
                p["state"] = p["state"] or "対応済"
            for p in wrong_track:
                p["used"] = True
                if not x["tracking"]:
                    p["state"], p["note"] = "照合不可", f"{x['id']} の送り状番号が未登録"
                else:
                    p["state"] = "誤紐付け"
                    p["note"] = f"出荷番号 {x['id']} の送り状番号は {x['tracking']}（ファイルは {p['tracking'] or '読取不可'}）"
            for p in wrong_id:
                p["used"] = True
                p["state"] = "誤紐付け"
                p["note"] = f"送り状番号 {x['tracking']} は出荷番号 {x['id']} のもの（ファイルは {p['sid'] or '出荷番号なし'}）"
            if not x["tracking"]:
                verdict, level = "送り状番号未登録", WARN
                if wrong_track:
                    notes.append("伝票候補: " + ", ".join(p["name"] for p in wrong_track))
            elif wrong_track or wrong_id:
                verdict, level = "誤紐付け", ERROR
                notes.extend(p["note"] for p in wrong_track + wrong_id)
            elif len(correct) > 1:
                verdict, level = "重複添付", WARN
                notes.append("同じ伝票が複数: " + ", ".join(p["name"] for p in correct))
            elif correct:
                verdict, level = "添付済", OK
            else:
                verdict, level = "未添付", WARN
            counts[verdict] += 1
            files = ", ".join(p["name"] for p in correct + wrong_track + wrong_id)
            rec_rows.append([x["id"], x["order"], x["carrier"], x["tracking"], x["date"], files, verdict, "／".join(notes)])
            items.append(Item(level, verdict, x["id"], files, "／".join(notes)))

        file_rows = []
        orphans = 0
        for p in parsed:
            if not p["used"]:
                if not p["sid"] and not p["tracking"]:
                    p["state"] = "番号を読み取れない"
                    p["note"] = "送り状番号の候補が複数" if p["ambiguous"] else "ファイル名に出荷番号・送り状番号がありません"
                else:
                    p["state"] = "対応レコードなし"
                orphans += 1
                items.append(Item(WARN, p["state"], p["name"], "", p["note"]))
            file_rows.append([p["name"], p["sid"], p["tracking"], p["state"], p["note"]])
        summary = {"業務": f"{self.id} {self.name}", "配送レコード数": len(recs), "伝票ファイル数": len(slips),
                   **counts, "対応先のない伝票": orphans}
        return Result(summary=summary, items=items, tables=[
            Table("添付検査結果", ["出荷番号", "注文番号", "配送業者", "送り状番号", "出荷日", "伝票ファイル", "判定", "備考"], rec_rows),
            Table("伝票ファイル照合", ["ファイル名", "読み取った出荷番号", "読み取った送り状番号", "状態", "備考"], file_rows),
        ])


TASK = SlipAttachmentTask()
