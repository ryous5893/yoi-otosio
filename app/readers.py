"""CSV・Excel・JSONの読み込みと値の検査。標準ライブラリのみ。"""
import csv
import io
import json
import re
import unicodedata
import zipfile
from collections import Counter
from datetime import date
from xml.etree import ElementTree as ET

ERROR, WARN = "エラー", "注意"

# 入力の種類: (業務ID, 標準のファイル名またはシート名, 必須列)。列の並び順は問わない。
KINDS = {
    "B06": ("B06", "制作依頼", ["依頼ID", "顧客", "品名", "優先度", "希望日"]),
    "B06rule": ("B06", "担当ルール", ["品名", "制作班"]),
    "B11": ("B11", "案件進捗", ["案件ID", "顧客", "品名", "納期", "状態"]),
    "B12": ("B12", "制作指示", ["案件ID", "品名", "部数", "印刷面"]),
    "B13": ("B13", "校正台帳", ["案件ID", "顧客", "校正状態", "修正回数"]),
    "B14": ("B14", "制作予定", ["案件ID", "制作班", "予定作業分", "状態"]),
    "B14cap": ("B14", "班別残容量", ["制作班", "本日残容量分"]),
    "B16": ("B16", "受注部数", ["案件ID", "品名", "受注部数", "予備率％"]),
    "B18": ("B18", "引渡し予定", ["案件ID", "品名", "工場", "予定日"]),
    "B19": ("B19", "制作実績", ["案件ID", "品名", "予定分", "超過分"]),
    "B20": ("B20", "進捗台帳", ["案件ID", "状態", "ボール保持者", "最終更新日"]),
    "B54": ("B54", "日報", ["案件ID", "班", "工程", "日付", "作業分"]),
}


class InputError(Exception):
    """ファイル全体が処理できない。"""


class Row(dict):
    """列名→文字列。file と line で元の位置を持つ。"""

    def __init__(self, values, file, line):
        super().__init__(values)
        self.file, self.line = file, line


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "").strip()


_CANON = {nfkc(c): c for _, _, cols in KINDS.values() for c in cols}


def to_table(records, label):
    """[(行番号, [値...])] を (列名, Row一覧, 指摘) にする。"""
    records = [(n, v) for n, v in records if any(str(x).strip() for x in v)]
    if not records:
        raise InputError("データがありません")
    header = [_CANON.get(nfkc(h), nfkc(h)) for h in records[0][1]]
    while header and not header[-1]:
        header.pop()
    dup = [h for h, n in Counter(header).items() if n > 1]
    if dup:
        raise InputError("同じ列名が複数あります: " + "、".join(dup))
    rows, issues = [], []
    for n, v in records[1:]:
        extra = [x for x in v[len(header):] if str(x).strip()]
        if extra or len(v) < len(header):
            issues.append((ERROR, label, n,
                           f"列数が見出しと合いません（見出し{len(header)}列、この行{len(v)}列）"))
        v = list(v) + [""] * (len(header) - len(v))
        rows.append(Row({h: str(x).strip() for h, x in zip(header, v)}, label, n))
    return header, rows, issues


def decode(data):
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    raise InputError("文字コードを判別できません（UTF-8 または Shift_JIS にしてください）")


def read_csv(data, label):
    reader = csv.reader(io.StringIO(decode(data), newline=""), strict=True)
    records, start = [], 1
    try:
        for v in reader:
            records.append((start, v))
            start = reader.line_num + 1
    except csv.Error as e:
        raise InputError(f"{start}行目付近のCSV形式が不正です（{e}）")
    return to_table(records, label)


def read_xlsx(data):
    """シート名→[(行番号, 値一覧)]。"""
    m = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rid = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"

    def cell_text(c, shared):
        v, t = c.find(m + "v"), c.get("t")
        if t == "inlineStr":
            return "".join(x.text or "" for x in c.iter(m + "t"))
        if v is None:
            return ""
        if t == "s":
            return shared[int(v.text)]
        return re.sub(r"^(-?\d+)\.0+$", r"\1", v.text or "")

    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(m + "si"):
                # ふりがな(rPh)は読まない
                shared.append("".join(t.text or "" for p in [si, *si.findall(m + "r")]
                                      for t in p.findall(m + "t")))
        rels = {r.get("Id"): r.get("Target")
                for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        out = {}
        for s in ET.fromstring(z.read("xl/workbook.xml")).iter(m + "sheet"):
            target = rels[s.get(rid)]
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target
            records = []
            for r in ET.fromstring(z.read(path)).iter(m + "row"):
                vals = {}
                for c in r.findall(m + "c"):
                    col = 0
                    for ch in re.match(r"[A-Z]+", c.get("r")).group():
                        col = col * 26 + ord(ch) - 64
                    vals[col] = cell_text(c, shared)
                records.append((int(r.get("r")), [vals.get(i, "") for i in range(1, max(vals, default=0) + 1)]))
            # Excelは行末の空セルを省略するので、最も広い行の幅まで補う
            width = max((len(v) for _, v in records), default=0)
            out[s.get("name")] = [(n, v + [""] * (width - len(v))) for n, v in records]
        return out
    except (zipfile.BadZipFile, KeyError, ET.ParseError, AttributeError, IndexError, ValueError, TypeError) as e:
        raise InputError(f"Excelファイルを読めません（{type(e).__name__}）")


def read_orders(data):
    try:
        doc = json.loads(decode(data))
    except json.JSONDecodeError as e:
        raise InputError(f"JSONの形式が不正です（{e.lineno}行目付近）")
    except RecursionError:
        raise InputError("JSONの形式が不正です")
    if not isinstance(doc, dict) or not isinstance(doc.get("orders"), list):
        raise InputError("JSONに orders 配列がありません")
    return doc["orders"]


class Check:
    """値を検査し、問題を元ファイルと行番号つきで記録する。"""

    def __init__(self):
        self.issues = []

    def add(self, level, row, text):
        self.issues.append((level, row.file, row.line, text))

    def number(self, row, col):
        s = nfkc(row[col]).replace(",", "")
        if not s:
            self.add(ERROR, row, f"「{col}」が空欄です")
        elif not re.fullmatch(r"[0-9]+", s):
            self.add(ERROR, row, f"「{col}」が0以上の整数ではありません: {row[col]}")
        else:
            return int(s)
        return None

    def day(self, row, col):
        s = nfkc(row[col])
        if not s:
            self.add(ERROR, row, f"「{col}」が空欄です")
            return None
        m = re.fullmatch(r"([0-9]{4})[-/]([0-9]{1,2})[-/]([0-9]{1,2})", s)
        try:
            return date(*map(int, m.groups()))
        except (AttributeError, ValueError):
            self.add(ERROR, row, f"「{col}」が日付ではありません: {row[col]}")
            return None

    def choice(self, row, col, allowed):
        if row[col] in allowed:
            return True
        self.add(ERROR, row, f"「{col}」が空欄です" if not row[col] else
                 f"「{col}」が想定外の値です: {row[col]}（想定: {'、'.join(allowed)}）")
        return False

    def filled(self, row, cols, level=ERROR):
        missing = [c for c in cols if not row.get(c)]
        for c in missing:
            self.add(level, row, f"「{c}」が空欄です")
        return not missing

    def duplicates(self, rows, cols):
        seen = {}
        for r in rows:
            key = tuple(r[c] for c in cols)
            if not all(key):
                continue
            if key in seen:
                f = seen[key]
                self.add(WARN, r, f"重複候補: {'・'.join(cols)}が {f.file} {f.line}行目と同じです"
                                  f"（{' / '.join(key)}）。両方とも残しています")
            else:
                seen[key] = r
