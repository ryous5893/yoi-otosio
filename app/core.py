"""11業務の計算と、入力ファイルの振り分け。画面や保存先には依存しない。"""
import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from math import ceil
from pathlib import Path

from readers import (ERROR, KINDS, WARN, Check, InputError, Row, nfkc, read_csv, read_orders,
                     read_xlsx, to_table)

SETTINGS = json.loads((Path(__file__).parent / "settings.json").read_text(encoding="utf-8"))

NAMES = {
    "B06": "制作依頼の振り分け", "B11": "納期遅延の抽出", "B12": "印刷面数の集計",
    "B13": "校正回数の超過確認", "B14": "制作班の残工数集計", "B16": "予備部数込みの製造指示",
    "B18": "工場別の翌営業日引渡し一覧", "B19": "制作実績と予定の差異抽出",
    "B20": "担当別の滞留案件通知", "B53": "受注JSONを制作明細に変換",
    "B54": "制作班の日報ファイル統合",
}
NEEDS = {"B06": ["B06", "B06rule"], "B14": ["B14", "B14cap"]}
PROGRESS = ["完了", "校正中", "制作中", "未着手"]


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s).strip(" .") or "名称なし"


def total(rows, i):
    return sum(r[i] for r in rows)


# ---------- 業務ごとの計算 ----------
# 戻り値: ({ファイル名: (列, 行一覧)}, [(照合項目, 値)])
# 計算に必要な値が欠けた行は成果物に入れず、エラーとして記録する。

def b06(src, ck, _):
    rules = {}
    for r in src["B06rule"]:
        if ck.filled(r, ["品名", "制作班"]):
            first = rules.setdefault(r["品名"], r["制作班"])
            if first != r["制作班"]:
                ck.add(ERROR, r, f"「{r['品名']}」の担当班が複数あります。先の行の {first} を使いました")
    teams = {t: [] for t in rules.values()}
    rows = src["B06"]
    ck.duplicates(rows, ["依頼ID"])
    hold = unassigned = 0
    for r in rows:
        if r["優先度"] == "保留":
            hold += 1
            continue
        ok = ck.filled(r, ["依頼ID"]) & ck.choice(r, "優先度", ["至急", "通常", "保留"])
        d = ck.day(r, "希望日")
        ck.filled(r, ["顧客"], WARN)
        team = rules.get(r["品名"])
        if team is None:
            ck.add(ERROR, r, f"未割当: 品名「{r['品名']}」が担当ルールにありません")
        if not ok or d is None or team is None:
            unassigned += 1
            continue
        teams[team].append((r["優先度"] != "至急", d, r["依頼ID"], r))
    cols = KINDS["B06"][2]
    out = {safe_name(t) + ".csv": (cols, [[x[3][c] for c in cols] for x in sorted(v, key=lambda x: x[:3])])
           for t, v in teams.items()}
    return out, [("依頼", len(rows)), ("保留（送らない）", hold), ("未割当・要修正", unassigned),
                 *[(t, len(v)) for t, v in teams.items()]]


def b11(src, ck, base):
    rows, res, today, undecided = src["B11"], [], 0, 0
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        ok = ck.filled(r, ["案件ID"]) & ck.choice(r, "状態", PROGRESS)
        if r["状態"] == "完了":
            continue
        d = ck.day(r, "納期")
        if not ok or d is None:
            undecided += 1
            continue
        today += d == base
        if d < base:
            ck.filled(r, ["顧客", "品名"], WARN)
            res.append([r["案件ID"], r["顧客"], r["品名"], r["状態"], (base - d).days])
    res.sort(key=lambda x: (-x[4], x[0]))
    return ({"遅延一覧.csv": (["案件ID", "顧客", "品名", "状態", "遅延日数"], res)},
            [("案件", len(rows)), ("完了", sum(r["状態"] == "完了" for r in rows)), ("遅延", len(res)),
             ("納期当日（遅延に含めない）", today), ("判定できない行", undecided)])


def b12(src, ck, _):
    rows, agg = src["B12"], {}
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        ck.filled(r, ["案件ID"], WARN)
        n = ck.number(r, "部数")
        if ck.filled(r, ["品名"]) & ck.choice(r, "印刷面", ["片面", "両面"]) and n is not None:
            a = agg.setdefault(r["品名"], [0, 0])
            a[0] += n
            a[1] += n * (2 if r["印刷面"] == "両面" else 1)
    res = [[k, *v] for k, v in agg.items()]
    return ({"品名別面数.csv": (["品名", "合計部数", "印刷面数"], res)},
            [("制作指示", len(rows)), ("品名", len(res)), ("合計部数", total(res, 1)), ("合計印刷面数", total(res, 2))])


def b13(src, ck, _):
    rows, res = src["B13"], []
    free, least, unit = (SETTINGS[k] for k in ("校正の無料回数", "校正の抽出回数", "校正の追加単価"))
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        ok = ck.filled(r, ["案件ID"]) & ck.choice(r, "校正状態", ["初校", "再校", "校了"])
        if r["校正状態"] == "校了":
            continue
        n = ck.number(r, "修正回数")
        if ok and n is not None and n >= least:
            ck.filled(r, ["顧客"], WARN)
            res.append([r["案件ID"], r["顧客"], r["校正状態"], n, max(0, n - free) * unit])
    return ({"超過確認.csv": (["案件ID", "顧客", "校正状態", "修正回数", "追加料金"], res)},
            [("案件", len(rows)), ("校了", sum(r["校正状態"] == "校了" for r in rows)), ("抽出", len(res)),
             ("上限到達（無料）", sum(x[4] == 0 for x in res)), ("超過（有料）", sum(x[4] > 0 for x in res)),
             ("追加料金の合計", total(res, 4))])


def b14(src, ck, _):
    rows, cap = src["B14"], {}
    for r in src["B14cap"]:
        n = ck.number(r, "本日残容量分")
        if ck.filled(r, ["制作班"]) and n is not None:
            if r["制作班"] in cap:
                ck.add(ERROR, r, f"{r['制作班']} の残容量が複数あります。先の行を使いました")
            cap.setdefault(r["制作班"], n)
    ck.duplicates(rows, ["案件ID"])
    agg = {t: [0, 0] for t in cap}
    for r in rows:
        ok = ck.choice(r, "状態", ["未完了", "完了"])
        if r["状態"] == "完了":
            continue
        n = ck.number(r, "予定作業分")
        if not ck.filled(r, ["制作班"]) or not ok or n is None:
            continue
        if r["制作班"] not in cap:
            ck.add(ERROR, r, f"制作班「{r['制作班']}」の残容量がないため集計に入れていません")
            continue
        agg[r["制作班"]][0] += 1
        agg[r["制作班"]][1] += n
    res = [[t, c, m, cap[t], max(0, m - cap[t])] for t, (c, m) in sorted(agg.items())]
    return ({"班別残工数.csv": (["制作班", "未完了件数", "残工数分", "本日残容量分", "超過分"], res)},
            [("作業予定", len(rows)), ("未完了", total(res, 1)), ("残工数分の合計", total(res, 2)),
             ("容量を超えている班", sum(x[4] > 0 for x in res))])


def b16(src, ck, _):
    rows, res = src["B16"], []
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        n = ck.number(r, "受注部数")
        s = nfkc(r["予備率％"]).rstrip("%")
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", s):
            ck.add(ERROR, r, f"「予備率％」が数値ではありません: {s}" if s else "「予備率％」が空欄です")
            continue
        if not ck.filled(r, ["案件ID"]) or n is None:
            continue
        ck.filled(r, ["品名"], WARN)
        spare = ceil(n * Fraction(s) / 100)  # 小数誤差で1部増えないよう分数で計算
        res.append([r["案件ID"], r["品名"], n, spare, n + spare])
    return ({"製造指示.csv": (["案件ID", "品名", "受注部数", "予備部数", "製造指示部数"], res)},
            [("受注", len(rows)), ("製造指示", len(res)), ("受注部数の合計", total(res, 2)),
             ("予備部数の合計", total(res, 3)), ("製造指示部数の合計", total(res, 4))])


def next_business_day(d):
    d += timedelta(1)
    while d.weekday() >= 5 or d.isoformat() in SETTINGS["祝日・休業日"]:
        d += timedelta(1)
    return d


def b18(src, ck, base):
    rows, target = src["B18"], next_business_day(base)
    if not any(h.startswith(str(target.year)) for h in SETTINGS["祝日・休業日"]):
        ck.issues.append((WARN, "settings.json", "",
                          f"{target.year}年の祝日が未登録です。翌営業日 {target} が正しいか確認してください"))
    ck.duplicates(rows, ["案件ID"])
    out = {f: [] for f in SETTINGS["工場"]}
    for r in rows:
        if ck.day(r, "予定日") != target or not ck.filled(r, ["案件ID", "工場"]):
            continue
        ck.filled(r, ["品名"], WARN)
        if r["工場"] not in SETTINGS["工場"]:
            ck.add(WARN, r, f"設定にない工場です: {r['工場']}。別ファイルに出力しました")
        out.setdefault(r["工場"], []).append([r["案件ID"], r["品名"], r["予定日"]])
    return ({safe_name(k) + ".csv": (["案件ID", "品名", "予定日"], sorted(v, key=lambda x: x[0]))
             for k, v in out.items()},
            [("引渡し予定", len(rows)), ("翌営業日", f"{target}（{'月火水木金土日'[target.weekday()]}）"),
             *[(k, len(v)) for k, v in out.items()]])


def b19(src, ck, _):
    rows, res, limit = src["B19"], [], SETTINGS["超過率しきい値"]
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        plan, over = ck.number(r, "予定分"), ck.number(r, "超過分")
        if not ck.filled(r, ["案件ID"]) or plan is None or over is None:
            continue
        if plan == 0:
            ck.add(ERROR, r, "予定分が0のため超過率を計算できません")
            continue
        if over * 100 >= plan * limit:  # 丸める前の値で判定
            ck.filled(r, ["品名"], WARN)
            rate = (Decimal(over * 100) / plan).quantize(Decimal("0.1"), ROUND_HALF_UP)
            res.append([r["案件ID"], r["品名"], plan, plan + over, str(rate)])
    return ({"超過案件.csv": (["案件ID", "品名", "予定分", "実績分", "超過率％"], res)},
            [("制作実績", len(rows)), (f"超過率{limit}％以上", len(res))])


def b20(src, ck, base):
    rows, who, undecided = src["B20"], defaultdict(list), 0
    ck.duplicates(rows, ["案件ID"])
    for r in rows:
        ok = ck.choice(r, "状態", PROGRESS)
        if r["状態"] == "完了":
            continue
        d = ck.day(r, "最終更新日")
        if not ck.filled(r, ["案件ID", "ボール保持者"]) or not ok or d is None:
            undecided += 1
            continue
        if d > base:
            ck.add(WARN, r, f"最終更新日が基準日より後です: {r['最終更新日']}")
        if (base - d).days >= SETTINGS["滞留日数"]:
            who[r["ボール保持者"]].append(r["案件ID"])
    res = [[k, len(v), ";".join(sorted(v))] for k, v in sorted(who.items())]
    return ({"滞留通知.csv": (["ボール保持者", "件数", "案件ID一覧"], res)},
            [("案件", len(rows)), ("完了", sum(r["状態"] == "完了" for r in rows)),
             ("滞留", total(res, 1)), ("判定できない行", undecided)])


def _text(v):
    return "" if v is None or isinstance(v, (dict, list, bool)) else str(v).strip()


def b53(src, ck, _):
    """明細を省略しない業務なので、値が欠けた明細も空欄のまま出力してエラーにする。"""
    orders, label = src["B53"]
    rows, seen = [], {}
    for i, o in enumerate(orders, 1):
        at = Row({}, label, f"受注{i}件目")
        if not isinstance(o, dict):
            ck.add(ERROR, at, "受注の形式が不正です")
            continue
        head = {"受注ID": _text(o.get("order_id")), "顧客": _text(o.get("customer"))}
        oid = head["受注ID"]
        at.update(head)
        ck.filled(at, ["受注ID", "顧客"])
        if oid and oid in seen:
            ck.add(WARN, at, f"重複候補: 受注ID {oid} が受注{seen[oid]}件目と同じです。両方とも残しています")
        seen.setdefault(oid, i)
        items = o.get("items")
        if not isinstance(items, list) or not items:
            ck.add(ERROR, at, f"{oid} に明細がありません")
            continue
        lines, same = {}, {}
        for j, it in enumerate(items, 1):
            bad = not isinstance(it, dict)
            it = {} if bad else it
            r = Row({**head, "行番号": _text(it.get("line_no")), "商品コード": _text(it.get("product_code")),
                     "数量": _text(it.get("qty"))}, label, f"受注{i}件目・明細{j}件目")
            rows.append(r)
            if bad:
                ck.add(ERROR, r, f"{oid} の明細の形式が不正です")
                continue
            ck.filled(r, ["商品コード"])
            ck.number(r, "行番号")
            ck.number(r, "数量")
            no, key = r["行番号"], (r["商品コード"], r["数量"])
            if no and no in lines:
                ck.add(WARN, r, f"重複候補: {oid} の行番号 {no} が明細{lines[no]}件目と同じです。両方とも残しています")
            if all(key) and key in same:
                ck.add(WARN, r, f"重複候補: {oid} の明細{same[key]}件目と商品コード・数量が同じです"
                                f"（{key[0]} / {key[1]}）。両方とも残しています")
            lines.setdefault(no, j)
            same.setdefault(key, j)
    src["B53rows"] = rows
    cols = ["受注ID", "顧客", "行番号", "商品コード", "数量"]
    in_json = sum(len(o["items"]) for o in orders if isinstance(o, dict) and isinstance(o.get("items"), list))
    qty = sum(int(r["数量"]) for r in rows if re.fullmatch(r"[0-9]+", r["数量"]))
    return ({"制作明細.csv": (cols, [[r[c] for c in cols] for r in rows])},
            [("受注", len(orders)), ("JSONの明細", in_json), ("出力した明細", len(rows)), ("数量の合計", qty)])


def b54(src, ck, _):
    """統合日報には全行を残す。作業分が不正な行は集計にだけ入れない。"""
    rows, agg, cols = src["B54"], {}, KINDS["B54"][2]
    ck.duplicates(rows, ["案件ID", "班", "工程", "日付"])
    per_file, per_team = Counter(r.file for r in rows), Counter(r["班"] for r in rows)
    if len(per_file) < 3:
        ck.issues.append((WARN, "日報", "", f"日報が{len(per_file)}ファイルです。3班そろっているか確認してください"))
    for r in rows:
        ok = ck.filled(r, ["案件ID", "班", "工程"])
        ck.day(r, "日付")
        stem = Path(r.file).stem
        if re.fullmatch(r".班", stem) and r["班"] and r["班"] != stem:
            ck.add(WARN, r, f"ファイル名は{stem}ですが、班の列は「{r['班']}」です")
        n = ck.number(r, "作業分")
        if ok and n is not None:
            agg[(r["班"], r["工程"])] = agg.get((r["班"], r["工程"]), 0) + n
    merged = [[r[c] for c in cols] for r in sorted(rows, key=lambda r: r["案件ID"])]
    res = [[*k, v] for k, v in sorted(agg.items())]
    return ({"統合日報.csv": (cols, merged), "班別工程集計.csv": (["班", "工程", "合計作業分"], res)},
            [*[(f"入力 {f}", n) for f, n in per_file.items()], ("統合後の行", len(merged)),
             *[(t or "（班なし）", f"{n}行 / {sum(v for k, v in agg.items() if k[0] == t)}分")
               for t, n in sorted(per_team.items())],
             ("作業分の合計", sum(agg.values()))])


TASKS = {"B06": b06, "B11": b11, "B12": b12, "B13": b13, "B14": b14, "B16": b16,
         "B18": b18, "B19": b19, "B20": b20, "B53": b53, "B54": b54}


# ---------- 入力の振り分けと実行 ----------

def _by_name(name):
    stem = Path(name).stem
    if stem == "受注データ":
        return "B53"
    return next((k for k, (_, std, _) in KINDS.items()
                 if stem == std or (k == "B54" and re.fullmatch(r".班", stem))), None)


def _classify(header, name):
    """列構成で種類を決める。名前は一致するのに列が足りないものは不足列を返す。"""
    named = _by_name(name)
    hits = [k for k, (_, _, need) in KINDS.items() if set(need) <= set(header)]
    if hits:
        return (named if named in hits else max(hits, key=lambda k: len(KINDS[k][2]))), []
    if named in KINDS:
        return named, [c for c in KINDS[named][2] if c not in header]
    return None, []


class _Intake:
    def __init__(self):
        self.src, self.issues, self.used = defaultdict(list), defaultdict(list), defaultdict(list)
        self.origin, self.broken, self.skipped = {}, set(), []

    def fail(self, task, label, line, text):
        self.issues[task].append((ERROR, label, line, text))
        self.broken.add(task)

    def table(self, table, name, label):
        header, rows, bad = table
        kind, missing = _classify(header, name)
        if kind is None:
            return False
        task = KINDS[kind][0]
        self.used[task].append(label)
        if missing:
            self.fail(task, label, rows[0].line - 1 if rows else 1, "必要な列がありません: " + "、".join(missing))
        elif kind != "B54" and kind in self.origin:
            self.fail(task, label, "", f"{self.origin[kind]} と同じ種類のファイルです。1回に1つだけ選んでください")
        else:
            self.origin[kind] = label
            self.issues[task] += bad
            self.src[kind] += rows
        return True

    def file(self, path, data):
        name = path.replace("\\", "/").split("/")[-1]
        ext = Path(name).suffix.lower()
        try:
            if ext == ".csv":
                if not self.table(read_csv(data, name), name, name):
                    self.skipped.append((path, "対象11業務の列構成と一致しません"))
            elif ext == ".xlsx":
                found = False
                for sheet, records in read_xlsx(data).items():
                    if any(any(v) for _, v in records):
                        label = f"{name}［{sheet}］"
                        found |= self.table(to_table(records, label), sheet, label)
                if not found:
                    self.skipped.append((path, "対象11業務のシートがありません"))
            elif ext == ".json":
                orders = read_orders(data)
                self.used["B53"].append(name)
                if "B53" in self.origin:
                    self.fail("B53", name, "", "受注JSONが複数あります。1回に1つだけ選んでください")
                else:
                    self.origin["B53"] = name
                    self.src["B53"] = (orders, name)
            else:
                self.skipped.append((path, "対象外の形式です"))
        except InputError as e:
            kind = _by_name(name)
            if kind:
                task = "B53" if kind == "B53" else KINDS[kind][0]
                self.used[task].append(name)
                self.fail(task, name, "", str(e))
            else:
                self.skipped.append((path, str(e)))


def run(files, dates=None):
    """files: [(名前, bytes)]、dates: {"B11": "YYYY-MM-DD", ...}"""
    base = {k: date.fromisoformat((dates or {}).get(k) or v) for k, v in SETTINGS["基準日"].items()}
    box = _Intake()
    for path, data in files:
        box.file(path, data)

    results = []
    for task, fn in TASKS.items():
        if not box.used[task]:
            continue
        if task not in box.broken:
            for k in NEEDS.get(task, []):
                if k not in box.origin:
                    box.fail(task, KINDS[k][1], "", "このファイル（シート）がないため処理できません")
        ck = Check()
        ck.issues += box.issues[task]
        stopped = task in box.broken
        outputs, summary = ({}, []) if stopped else fn(box.src, ck, base.get(task))
        levels = {i[0] for i in ck.issues}
        results.append({
            "id": task, "name": NAMES[task], "inputs": box.used[task],
            "date": base[task].isoformat() if task in base else None,
            "status": "処理できません" if stopped else "要修正" if ERROR in levels else "注意あり" if levels else "問題なし",
            "outputs": [{"file": f, "columns": c, "rows": r} for f, (c, r) in outputs.items()],
            "summary": summary, "issues": ck.issues,
        })

    cases = []
    for k, rows in box.src.items():
        if k in ("B53", "B06rule", "B14cap"):
            continue
        for r in rows:
            cid = r.get("案件ID") or r.get("依頼ID") or r.get("受注ID")
            if cid:
                cases.append({"id": cid, "task": "B53" if k == "B53rows" else k,
                              "file": r.file, "line": r.line, "values": dict(r)})
    return {"results": results, "skipped": box.skipped, "cases": cases}


def to_csv(columns, rows):
    """元データと同じBOM付きUTF-8（Excelで開いても文字化けしない）。"""
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(columns)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")
