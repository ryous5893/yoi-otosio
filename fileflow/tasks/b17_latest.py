"""B17 最新版データの抽出: 版管理台帳から文書ごとの最新版を選ぶ。

判定ルール
1. 版番号で比較する（v1.2 / rev3 / 第2版 / 初版 / 1.10 など。区切りごとに数値比較し 1.10 > 1.9）。
2. 同じ版が複数あれば更新日時の新しい方を採用する。
3. 版も更新日時も同じなら「同順位」とし、自動では選ばない。
4. 版を読み取れない行（空欄・「最終」「final」等）は比較から外す。文書の全行が版不明なら「版不明」として自動では選ばない。
5. 版不明の行や低い版の方が更新日時が新しい場合は「要確認」として知らせる。
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from ..util import col, fmt_dt, nfkc, parse_datetime, read_csv
from .base import ERROR, OK, WARN, Item, Param, Result, Table, Task

_VERSION_PATTERNS = [
    re.compile(r"(?:v|ver\.?|version|rev\.?|r)?\s*(\d+(?:\.\d+)*)"),
    re.compile(r"第\s*(\d+(?:\.\d+)*)\s*版"),
    re.compile(r"(\d+(?:\.\d+)*)\s*版"),
]
_FILENAME_VERSION = [
    re.compile(r"(?:^|[_\-\s.(])(?:v|ver\.?|rev\.?)\s*(\d+(?:\.\d+)*)(?=$|[_\-\s.)])", re.I),
    re.compile(r"第\s*(\d+)\s*版"),
]


def parse_version(value: str) -> tuple[int, ...] | None:
    s = nfkc(value).lower()
    if not s:
        return None
    if s in ("初版", "原版"):
        return (1,)
    for pat in _VERSION_PATTERNS:
        m = pat.fullmatch(s)
        if m:
            nums = [int(x) for x in m.group(1).split(".")]
            while len(nums) > 1 and nums[-1] == 0:
                nums.pop()
            return tuple(nums)
    return None


def version_from_filename(name: str) -> tuple[int, ...] | None:
    stem = nfkc(os.path.splitext(name)[0])
    for pat in _FILENAME_VERSION:
        m = pat.search(stem)
        if m:
            return parse_version(m.group(1))
    return None


def vstr(v: tuple[int, ...] | None) -> str:
    return ".".join(map(str, v)) if v else ""


class LatestVersionTask(Task):
    id = "B17"
    name = "最新版データの抽出"
    unit = "版管理台帳1式"
    description = "版管理台帳から文書ごとの最新版を抽出し、同順位・版不明を要確認として示す。"
    input_formats = "版管理台帳CSV（文書ID, 文書名, ファイル名, 版, 更新日時）。版が空欄ならファイル名の _v2 / rev3 / 第2版 を読む"
    params = [
        Param("ledger", "版管理台帳CSV", "file"),
        Param("source_dir", "版データのフォルダ", "dir", required=False,
              help="指定すると実行時に採用ファイルを出力フォルダの「最新版」へコピーする（上書きしない）"),
    ]

    def _select(self, params: dict):
        rows = read_csv(params["ledger"])
        docs: dict[str, list[dict]] = {}
        items, bad = [], []
        for r in rows:
            doc_id = nfkc(col(r, "文書ID", "管理番号", "doc_id"))
            fname = col(r, "ファイル名", "file")
            raw_v = col(r, "版", "版数", "version")
            raw_t = col(r, "更新日時", "更新日", "updated_at")
            if not doc_id:
                bad.append([r.line_no, fname, "文書IDが空です"])
                items.append(Item(ERROR, "台帳不備", f"台帳:{r.line_no}", fname, "文書IDが空です"))
                continue
            v = parse_version(raw_v)
            v_src = "版列"
            if v is None and not raw_v:
                v = version_from_filename(fname)
                v_src = "ファイル名"
            t = parse_datetime(raw_t)
            docs.setdefault(doc_id, []).append({
                "line": r.line_no, "doc_id": doc_id, "doc_name": col(r, "文書名", "name"), "file": fname,
                "raw_v": raw_v, "v": v, "v_src": v_src if v else "", "raw_t": raw_t, "t": t,
            })

        out_rows, adopted = [], []
        counts = {"採用": 0, "要確認": 0, "同順位": 0, "版不明": 0}
        for doc_id in sorted(docs):
            cands = docs[doc_id]
            known = [c for c in cands if c["v"]]
            unknown = [c for c in cands if not c["v"]]
            notes = []
            for c in cands:
                if c["raw_t"] and c["t"] is None:
                    notes.append(f"更新日時を読めない行: {c['file']}（{c['raw_t']}）")
                if not c["v"]:
                    notes.append(f"版不明: {c['file']}（版「{c['raw_v'] or '空欄'}」）")
            pick, verdict, level, tied = None, "", OK, []
            if not known:
                verdict, level = "版不明", ERROR
                newest = max((c for c in cands if c["t"]), key=lambda c: c["t"], default=None)
                if newest:
                    notes.append(f"参考: 更新日時が最も新しいのは {newest['file']}")
            else:
                top_v = max(c["v"] for c in known)
                top = [c for c in known if c["v"] == top_v]
                if len(top) > 1:
                    dated = [c for c in top if c["t"]]
                    latest_t = max((c["t"] for c in dated), default=None)
                    tied = [c for c in top if c["t"] == latest_t] if latest_t else top
                    if len(tied) == 1 and len(dated) == len(top):
                        pick = tied[0]
                        notes.insert(0, f"版{vstr(top_v)}が{len(top)}行あり、更新日時が最新の行を採用")
                    else:
                        verdict, level = "同順位", WARN
                        notes.insert(0, "版・更新日時が同じ候補: " + ", ".join(c["file"] for c in tied))
                else:
                    pick = top[0]
                if pick:
                    verdict = "採用"
                    if pick["t"]:
                        newer_unknown = [c for c in unknown if c["t"] and c["t"] > pick["t"]]
                        newer_lower = [c for c in known if c is not pick and c["v"] < pick["v"] and c["t"] and c["t"] > pick["t"]]
                        if newer_unknown:
                            verdict, level = "要確認", WARN
                            notes.insert(0, "版不明の行の方が更新日時が新しい: " + ", ".join(c["file"] for c in newer_unknown))
                        if newer_lower:
                            verdict, level = "要確認", WARN
                            notes.insert(0, "低い版の方が更新日時が新しい: " + ", ".join(c["file"] for c in newer_lower))
            counts[verdict] += 1
            name = next((c["doc_name"] for c in cands if c["doc_name"]), "")
            out_rows.append([doc_id, name, pick["file"] if pick else "", vstr(pick["v"]) if pick else "",
                             fmt_dt(pick["t"]) if pick else "", pick["v_src"] if pick else "", verdict, len(cands),
                             ", ".join(c["file"] for c in tied) if verdict == "同順位" else "", "／".join(notes)])
            items.append(Item(level, verdict, doc_id, pick["file"] if pick else "", "／".join(notes)))
            if pick:
                adopted.append(pick)
        summary = {"業務": f"{self.id} {self.name}", "台帳行数": len(rows), "文書数": len(docs), **counts,
                   "台帳不備行": len(bad)}
        tables = [Table("最新版一覧", ["文書ID", "文書名", "採用ファイル", "版", "更新日時", "版の読取元", "判定", "候補行数", "同順位の候補", "備考"], out_rows)]
        if bad:
            tables.append(Table("台帳不備", ["行番号", "ファイル名", "理由"], bad))
        return Result(summary=summary, items=items, tables=tables), adopted

    def analyze(self, params: dict) -> Result:
        return self._select(params)[0]

    def run(self, params: dict, out_dir: str) -> Result:
        result, adopted = self._select(params)
        src = params.get("source_dir")
        if src:
            dest = Path(out_dir) / "最新版"
            dest.mkdir()
            copied = 0
            for c in adopted:
                p = Path(src) / c["file"]
                if not p.is_file():
                    result.items.append(Item(ERROR, "ファイルなし", c["doc_id"], c["file"], "版データのフォルダに採用ファイルがありません"))
                    continue
                target = dest / p.name
                if target.exists():
                    result.items.append(Item(WARN, "コピー省略", c["doc_id"], c["file"], "同名ファイルがコピー済み（上書きしません）"))
                    continue
                shutil.copy2(p, target)
                copied += 1
            result.summary["コピーしたファイル数"] = copied
            result.outputs.append(str(dest))
        return result


TASK = LatestVersionTask()
