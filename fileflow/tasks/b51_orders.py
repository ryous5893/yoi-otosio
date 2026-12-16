"""B51 受信メールから注文受付台帳を作成する。

- 入力: .eml ファイル（MIME・Base64・ISO-2022-JP 等に対応）。本文は text/plain を優先し、無ければ HTML からテキスト化する。
- 注文番号・明細行（商品コード／商品名／数量／単価）を読み取り、明細単位の台帳を作る。
- 同じ注文番号のメールは最初の1通だけを台帳に入れ、残りは「重複」として内容の一致・差異を示す。
- 注文番号や明細を読めない、明細らしい行を解釈できないメールは、台帳に入れず「解釈できないメール」に回す。
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import html
import re
from pathlib import Path

from ..util import fmt_dt, nfkc
from .base import ERROR, OK, WARN, Item, Param, Result, Table, Task

ORDER_NO = re.compile(r"(?:ご?注文番号|受注番号|order\s*(?:no\.?|number|#))\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-]{3,})", re.I)
ORDERER = re.compile(r"(?:ご注文者|注文者|お客様名|会社名)\s*[:]\s*(.+)")
TOTAL = re.compile(r"(?:ご?注文)?合計(?:金額)?(?:\(税込\))?\s*[:]?\s*([\d,]+)\s*円")
CODE = r"[A-Z]{1,4}-?\d{2,6}(?:-[A-Z0-9]{1,4})?"
LINE_INLINE = re.compile(
    rf"^[-・*●■]?\s*(?P<code>{CODE})\s+(?P<name>.+?)\s*(?:x|×|\*)\s*(?P<qty>[\d,]+)\s*(?:個|点|本|箱|冊|枚|セット|式)?"
    rf"(?:\s*[@＠]\s*(?P<price>[\d,]+)\s*円?)?\s*$")
LINE_TABLE = re.compile(rf"^\|?\s*(?P<code>{CODE})\s*[|\t]\s*(?P<name>[^|\t]+?)\s*[|\t]\s*(?P<qty>[\d,]+)\s*(?:[|\t]\s*(?P<price>[\d,]+)\s*円?)?\s*\|?$")
KV = re.compile(r"(商品コード|品番|商品名|品名|数量|単価)\s*[:]\s*([^/／]+?)\s*(?=[/／]|$)")
LOOKS_LIKE_ITEM = re.compile(rf"^[-・*●■|]?\s*{CODE}\b")


def _body_text(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeDecodeError):
        payload = part.get_payload(decode=True) or b""
        text = payload.decode("cp932", errors="replace")
    if part.get_content_subtype() == "html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</tr>|</div>|</li>", "\n", text)
        text = re.sub(r"(?i)</t[dh]>", "\t", text)
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return text


def _num(s: str | None) -> int | None:
    if s is None or s == "":
        return None
    return int(s.replace(",", ""))


def parse_order(text: str) -> dict:
    lines = [nfkc(l) for l in text.splitlines()]
    order_no = orderer = ""
    total = None
    items, bad_lines = [], []
    for l in lines:
        if not l or l.startswith(">"):
            continue
        if not order_no and (m := ORDER_NO.search(l)):
            order_no = m.group(1).upper()
            continue
        if not orderer and (m := ORDERER.search(l)):
            orderer = m.group(1).strip()
            continue
        if (m := TOTAL.search(l)) and not LOOKS_LIKE_ITEM.match(l):
            total = _num(m.group(1))
            continue
        m = LINE_INLINE.match(l) or LINE_TABLE.match(l)
        if m:
            items.append({"code": m["code"], "name": m["name"].strip(), "qty": _num(m["qty"]), "price": _num(m["price"])})
            continue
        kv = dict(KV.findall(l))
        if kv and ("商品コード" in kv or "品番" in kv):
            code = kv.get("商品コード") or kv.get("品番")
            qty = re.sub(r"\D", "", kv.get("数量", ""))
            price = re.sub(r"[^\d]", "", kv.get("単価", ""))
            if qty:
                items.append({"code": code.strip(), "name": (kv.get("商品名") or kv.get("品名") or "").strip(),
                              "qty": int(qty), "price": int(price) if price else None})
            else:
                bad_lines.append(l)
            continue
        if LOOKS_LIKE_ITEM.match(l):
            bad_lines.append(l)
    return {"order_no": order_no, "orderer": orderer, "total": total, "items": items, "bad_lines": bad_lines}


class OrderMailTask(Task):
    id = "B51"
    name = "受信メールから注文受付台帳を作成"
    unit = "メール20通"
    description = "注文メール(.eml)から注文番号・明細を読み取り、注文受付台帳を作る。重複と解釈できないメールを分けて示す。"
    input_formats = ("フォルダ内の .eml。本文に「注文番号: XXX」と明細行（例: A-100 ボールペン 黒 x 10 @ 120 / "
                     "表形式 A-100 | 商品名 | 10 | 120 / 商品コード: A-100 / 数量: 10 / 単価: 120円）")
    params = [Param("mail_dir", "メールフォルダ(.eml)", "dir")]

    def analyze(self, params: dict) -> Result:
        folder = Path(params["mail_dir"])
        if not folder.is_dir():
            raise ValueError(f"メールフォルダが見つかりません: {folder}")
        files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".eml")
        mails = []
        items: list[Item] = []
        bad_rows = []
        for p in files:
            try:
                msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
                date = email.utils.parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
                if date is not None:
                    date = date.replace(tzinfo=None)
                info = parse_order(_body_text(msg))
            except Exception as e:  # 壊れたメール
                bad_rows.append([p.name, "", "", f"メールを読み込めません: {type(e).__name__}: {e}"])
                items.append(Item(ERROR, "解釈不能", p.name, "", f"メールを読み込めません: {e}"))
                continue
            mails.append({"file": p.name, "date": date, "subject": str(msg["Subject"] or ""),
                          "from": str(msg["From"] or ""), "message_id": str(msg["Message-ID"] or "").strip(), **info})

        mails.sort(key=lambda m: (m["date"] is None, m["date"] or 0, m["file"]))
        ledger_rows, order_rows, dup_rows = [], [], []
        first_by_order: dict[str, dict] = {}
        seen_mid: dict[str, dict] = {}
        for m in mails:
            reason = ""
            if not m["order_no"]:
                reason = "注文番号が見つかりません（注文メールではない可能性）"
            elif m["bad_lines"]:
                reason = "解釈できない明細行: " + " ／ ".join(m["bad_lines"])
            elif not m["items"]:
                reason = "明細を読み取れません"
            if reason:
                bad_rows.append([m["file"], fmt_dt(m["date"]), m["subject"], reason])
                items.append(Item(ERROR, "解釈不能", m["file"], m["order_no"], reason))
                continue
            sig = [(i["code"], i["qty"], i["price"]) for i in m["items"]]
            if m["message_id"] and m["message_id"] in seen_mid:
                first = seen_mid[m["message_id"]]
                dup_rows.append([m["file"], m["order_no"], first["file"], "同一メール（Message-ID一致）", fmt_dt(m["date"])])
                items.append(Item(WARN, "重複（同一メール）", m["file"], m["order_no"], f"{first['file']} と同じメール"))
                continue
            if m["order_no"] in first_by_order:
                first = first_by_order[m["order_no"]]
                same = sig == [(i["code"], i["qty"], i["price"]) for i in first["items"]]
                kind = "重複（同一内容）" if same else "重複（内容差異・要確認）"
                dup_rows.append([m["file"], m["order_no"], first["file"], kind, fmt_dt(m["date"])])
                items.append(Item(WARN, kind, m["file"], m["order_no"], f"先に受信した {first['file']} を台帳に採用"))
                continue
            if m["message_id"]:
                seen_mid[m["message_id"]] = m
            first_by_order[m["order_no"]] = m
            amount_total = 0
            missing_price = False
            for n, it in enumerate(m["items"], 1):
                amount = it["qty"] * it["price"] if it["price"] is not None else None
                missing_price |= amount is None
                amount_total += amount or 0
                ledger_rows.append([fmt_dt(m["date"]), m["order_no"], m["orderer"], n, it["code"], it["name"], it["qty"],
                                    "" if it["price"] is None else it["price"], "" if amount is None else amount,
                                    m["file"], m["subject"]])
            check, level, note = "", OK, ""
            if m["total"] is not None:
                check = "一致" if (m["total"] == amount_total and not missing_price) else "不一致"
                if check == "不一致":
                    level, note = WARN, f"本文の合計 {m['total']:,} 円と明細の計 {amount_total:,} 円が異なります"
            if missing_price:
                level, note = WARN, (note + "／" if note else "") + "単価のない明細があります"
            order_rows.append([m["order_no"], fmt_dt(m["date"]), m["orderer"], len(m["items"]),
                               sum(i["qty"] for i in m["items"]), amount_total, "" if m["total"] is None else m["total"],
                               check, m["file"], note])
            items.append(Item(level, "台帳登録" if level == OK else "台帳登録（要確認）", m["file"], m["order_no"],
                              note or f"明細 {len(m['items'])} 行"))
        summary = {"業務": f"{self.id} {self.name}", "メール数": len(files), "台帳登録の注文数": len(order_rows),
                   "台帳の明細行数": len(ledger_rows), "重複メール": len(dup_rows), "解釈できないメール": len(bad_rows),
                   "合計不一致": sum(1 for r in order_rows if r[7] == "不一致")}
        return Result(summary=summary, items=items, tables=[
            Table("注文受付台帳", ["受信日時", "注文番号", "注文者", "行No", "商品コード", "商品名", "数量", "単価", "金額", "メールファイル", "件名"], ledger_rows),
            Table("注文一覧", ["注文番号", "受信日時", "注文者", "明細数", "合計数量", "明細金額計", "本文の合計", "合計照合", "メールファイル", "備考"], order_rows),
            Table("重複メール", ["メールファイル", "注文番号", "採用したメール", "種別", "受信日時"], dup_rows),
            Table("解釈できないメール", ["メールファイル", "受信日時", "件名", "理由"], bad_rows),
        ])


TASK = OrderMailTask()
