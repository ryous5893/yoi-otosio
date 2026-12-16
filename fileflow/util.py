"""共通ユーティリティ: 文字コード判定つきの読み込み、CSV入出力、日付・数値の正規化。"""
from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import unicodedata
from pathlib import Path
from typing import Iterable, Sequence

ENCODINGS = ("utf-8-sig", "cp932", "iso-2022-jp")


def nfkc(value: object) -> str:
    """全角英数・全角記号を半角へ寄せ、前後の空白を除く。"""
    if value is None:
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip()


def read_text(path: str | os.PathLike) -> tuple[str, str]:
    """UTF-8(BOM可) → CP932 → ISO-2022-JP の順に試して読み込む。(本文, 文字コード) を返す。"""
    data = Path(path).read_bytes()
    for enc in ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError(f"文字コードを判定できません: {path}")


class CsvRow(dict):
    """行番号つきの dict。キーは NFKC 正規化済みの列名。"""

    line_no: int = 0


def read_csv(path: str | os.PathLike) -> list[CsvRow]:
    text, _ = read_text(path)
    reader = csv.reader(io.StringIO(text))
    rows: list[CsvRow] = []
    header: list[str] | None = None
    for line_no, rec in enumerate(reader, start=1):
        if header is None:
            if not any(c.strip() for c in rec):
                continue
            header = [nfkc(c) for c in rec]
            continue
        if not any(c.strip() for c in rec):
            continue
        row = CsvRow()
        for i, name in enumerate(header):
            row[name] = rec[i].strip() if i < len(rec) else ""
        row.line_no = line_no
        rows.append(row)
    if header is None:
        raise ValueError(f"CSVが空です: {path}")
    return rows


def col(row: dict, *names: str, default: str = "") -> str:
    """列名の別名を順に探し、最初に見つかった値を返す。"""
    for n in names:
        key = nfkc(n)
        if key in row and row[key] != "":
            return row[key]
    return default


def has_col(rows: Sequence[dict], *names: str) -> bool:
    return bool(rows) and any(nfkc(n) in rows[0] for n in names)


def write_csv(path: str | os.PathLike, header: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    """Excel で開けるよう BOM 付き UTF-8 で書く。既存ファイルは上書きしない (mode='x')。"""
    with open(path, "x", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y%m%d%H%M%S",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y%m%d",
    "%Y.%m.%d",
)


def parse_datetime(value: str) -> dt.datetime | None:
    s = nfkc(value)
    if not s:
        return None
    s = re.sub(r"(\d{4})年(\d{1,2})月(\d{1,2})日", r"\1/\2/\3", s)
    s = s.replace("Z", "")
    s = re.sub(r"[+-]\d{2}:?\d{2}$", "", s).strip()
    s = re.sub(r"\.\d+$", "", s)
    for fmt in _DT_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def fmt_dt(value: dt.datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


def fmt_date(value: dt.date | dt.datetime | None) -> str:
    return value.strftime("%Y-%m-%d") if value else ""


def parse_int(value: str) -> int | None:
    s = nfkc(value).replace(",", "")
    if re.fullmatch(r"[+-]?\d+", s):
        return int(s)
    return None


def safe_component(value: str) -> str:
    """ファイル名に使えない文字を全角へ置換する。"""
    table = str.maketrans({"\\": "＼", "/": "／", ":": "：", "*": "＊", "?": "？",
                           '"': "”", "<": "＜", ">": "＞", "|": "｜"})
    return value.translate(table).strip(" .")


def expand_inputs(value, exts: set[str] | None = None) -> list[Path]:
    """パス指定（ファイル・フォルダ・それらのリスト）をファイルの一覧にする。
    フォルダは直下のファイルのうち exts に合うものだけを使う。ファイルを直接指定した場合は拡張子を問わない。"""
    if value in (None, ""):
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    out: list[Path] = []
    for v in items:
        p = Path(v)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.is_file() and (not exts or f.suffix.lower() in exts))
        elif p.is_file():
            out.append(p)
        else:
            raise ValueError(f"見つかりません: {v}")
    return out


def unique_dir(root: str | os.PathLike, name: str) -> Path:
    """root 配下に重複しないディレクトリを作る（既存は使わない）。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    candidate = root / name
    n = 2
    while True:
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            candidate = root / f"{name}_{n}"
            n += 1
