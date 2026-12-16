"""取り込んだファイル・フォルダの形式から、使う処理（業務）を推定する。"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from .util import nfkc, read_text

CARRIER_WORDS = ("ヤマト", "佐川", "郵便", "ゆうパック", "西濃", "yamato", "sagawa", "seino", "クロネコ")
DOC_WORDS = ("見積", "請求", "納品", "発注", "注文書", "領収", "契約", "invoice", "quote")

CSV_SIGNATURES = [
    ("B15", "projects", ("案件ID", "媒体")),
    ("B15", "submitted", ("案件ID", "ファイル名")),
    ("B17", "ledger", ("文書ID", "版")),
    ("B30", "shipments", ("出荷番号", "送り状番号")),
    ("B59", "terminals", ("端末ID", "端末名")),
    ("B59", "monitor", ("端末ID", "空き容量")),
    ("B60", "targets", ("対象ID",)),
]


def _csv_header(path: Path) -> list[str]:
    try:
        text, _ = read_text(path)
    except (OSError, ValueError):
        return []
    first = next((l for l in text.splitlines() if l.strip()), "")
    return [nfkc(c) for c in first.split(",")]


def _log_kind(path: Path) -> str | None:
    try:
        text, _ = read_text(path)
    except (OSError, ValueError):
        return None
    head = nfkc("\n".join(text.splitlines()[:30])).upper()
    if ",OK," in head or ",NG," in head:
        return "B55"
    if "BACKUP" in head or "バックアップ" in head or "STATUS=" in head:
        return "B60"
    return None


def detect(path: str) -> list[dict]:
    """[{task, param, path, reason}] を確からしい順に返す。"""
    p = Path(path)
    out: list[dict] = []
    if not p.exists():
        raise ValueError(f"見つかりません: {path}")
    if p.is_file():
        ext = p.suffix.lower()
        if ext == ".csv":
            header = _csv_header(p)
            for task, param, cols in CSV_SIGNATURES:
                if all(c in header for c in cols):
                    out.append({"task": task, "param": param, "path": str(p), "reason": f"列 {', '.join(cols)} を含むCSV"})
            if not out:
                kind = _log_kind(p)
                if kind:
                    out.append({"task": kind, "param": "log", "path": str(p), "reason": "ログ形式の行を含む"})
        elif ext in (".log", ".txt", ".tsv"):
            kind = _log_kind(p)
            if kind:
                out.append({"task": kind, "param": "log", "path": str(p), "reason": "ログ形式の行を含む"})
        elif ext == ".eml":
            out.append({"task": "B51", "param": "mail_dir", "path": str(p.parent), "reason": "メールファイル(.eml)"})
        return out
    files = [f for f in p.iterdir() if f.is_file()]
    exts = Counter(f.suffix.lower() for f in files)
    names = " ".join(nfkc(f.name).lower() for f in files)
    if exts[".eml"]:
        out.append({"task": "B51", "param": "mail_dir", "path": str(p), "reason": f".eml が {exts['.eml']} 件"})
    if any(w.lower() in names for w in CARRIER_WORDS):
        out.append({"task": "B56", "param": "source", "path": str(p), "reason": "配送業者名を含むファイル名"})
        out.append({"task": "B30", "param": "slips", "path": str(p), "reason": "伝票ファイルのフォルダ（添付漏れ検査）"})
    if any(w.lower() in names for w in DOC_WORDS):
        out.append({"task": "B08", "param": "source", "path": str(p), "reason": "書類種別を含むファイル名"})
    if any(f.suffix.lower() in (".log", ".txt") for f in files):
        kinds = {k for f in files if f.suffix.lower() in (".log", ".txt") and (k := _log_kind(f))}
        for k in sorted(kinds):
            out.append({"task": k, "param": "log", "path": str(p), "reason": "ログファイルのフォルダ"})
    subdirs = [d for d in p.iterdir() if d.is_dir()]
    if subdirs and all(any(x.is_file() for x in d.iterdir()) for d in subdirs[:5]) and not out:
        out.append({"task": "B15", "param": "submitted", "path": str(p), "reason": "案件IDごとの提出フォルダ"})
    for f in sorted(files):
        if f.suffix.lower() == ".csv":
            out.extend(detect(str(f)))
    return out
