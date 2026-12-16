"""共有用サンプル入力と期待結果（正解）を生成する。

- 業務一覧の「1回の処理単位」と同じ件数で作る（書類30件、案件50行、配送50行、メール20通、ログ80行 など）。
- 取引先・顧客・端末名はすべて架空（A商事、サンプル商店、PC001 など）。メールアドレスは example.com / example.jp のみ。
- expected.csv は生成側が意図したケースから書き出した正解で、アプリの出力から作ったものではない。
  tests/test_samples.py がアプリの結果と突き合わせる。

使い方: python samples/generate_samples.py   （samples/B08 等を作り直す）
"""
from __future__ import annotations

import base64
import csv
import datetime as dt
import random
import shutil
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import format_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = dt.datetime(2026, 12, 16, 9, 0, 0)


def fresh(task: str) -> Path:
    d = ROOT / task
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


def write_csv(path: Path, header, rows, encoding="utf-8-sig"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding=encoding) as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def dummy(path: Path, label: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"SAMPLE FILE: {label}\n".encode("utf-8"))


# ---------------------------------------------------------------- B08
def gen_b08():
    d = fresh("B08")
    inp = d / "input"
    M, U, X, C = "改名予定", "変更なし", "対象外", "衝突"
    cases = [
        ("見積書_A商事_20261201.pdf", M, "20261201_見積書_A商事.pdf"),
        ("20261202 請求書 株式会社B工業.pdf", M, "20261202_請求書_B工業.pdf"),
        ("【御見積書】Cシステムズ様 2026-12-03.pdf", M, "20261203_見積書_Cシステムズ.pdf"),
        ("invoice_D物産_2026.12.04.xlsx", M, "20261204_請求書_D物産.xlsx"),
        ("納品書(E運輸)20261205.PDF", M, "20261205_納品書_E運輸.pdf"),
        ("発注書_Fデザイン御中_令和8年12月6日.docx", M, "20261206_発注書_Fデザイン.docx"),
        ("20261207_領収書_A商事.pdf", U, "20261207_領収書_A商事.pdf"),
        ("契約書 (株)B工業 R8.12.08.pdf", M, "20261208_契約書_B工業.pdf"),
        ("見積書＿Ｃシステムズ＿２０２６１２０９.pdf", M, "20261209_見積書_Cシステムズ.pdf"),
        ("請求書_D物産_20261210 (1).pdf", C, ""),
        ("請求書_D物産_20261210.pdf", C, ""),
        ("20261211_納品書_E運輸.pdf", U, "20261211_納品書_E運輸.pdf"),
        ("納品書_E運輸_20261211.pdf", C, ""),
        ("memo.txt", X, ""),
        ("打合せメモ_A商事_20261212.pdf", X, ""),
        ("請求書_B工業.pdf", X, ""),
        ("見積書_20261212.pdf", X, ""),
        ("見積書_請求書_A商事_20261213.pdf", X, ""),
        ("~$見積書_A商事.xlsx", X, ""),
        ("Thumbs.db", X, ""),
        ("quotation-Fデザイン-20261214.pdf", M, "20261214_見積書_Fデザイン.pdf"),
        ("2026年12月15日 発注書 D物産.pdf", M, "20261215_発注書_D物産.pdf"),
        ("納品書_有限会社E運輸_20261216.xlsx", M, "20261216_納品書_E運輸.xlsx"),
        ("receipt_Cシステムズ_20261217.jpg", M, "20261217_領収書_Cシステムズ.jpg"),
        ("請求書 A商事 2026-12-18.pdf", M, "20261218_請求書_A商事.pdf"),
        ("見積_B工業_20261219 - コピー.pdf", M, "20261219_見積書_B工業.pdf"),
        ("PO_Fデザイン_20261220.pdf", M, "20261220_発注書_Fデザイン.pdf"),
        ("契約書_D物産_20261221.pdf", M, "20261221_契約書_D物産.pdf"),
        ("請求書_E運輸_20261322.pdf", X, ""),
        ("見積書_A商事_20261223.JPEG", M, "20261223_見積書_A商事.jpg"),
    ]
    assert len(cases) == 30
    for name, _, _ in cases:
        dummy(inp / name, name)
    write_csv(d / "expected.csv", ["元のファイル名", "期待結果", "期待する新しい名前"], cases)


# ---------------------------------------------------------------- B56
def gen_b56():
    d = fresh("B56")
    inp = d / "input"
    M, X, C = "改名予定", "対象外", "衝突"
    cases = [
        ("ヤマト_20261201_4512-3456-7801.pdf", M, "ヤマト運輸/20261201_ヤマト運輸_451234567801.pdf"),
        ("佐川急便 2026-12-01 123456789012.pdf", M, "佐川急便/20261201_佐川急便_123456789012.pdf"),
        ("yamato-20261202-451234567802.PDF", M, "ヤマト運輸/20261202_ヤマト運輸_451234567802.pdf"),
        ("ゆうパック_20261202_987654321098.pdf", M, "日本郵便/20261202_日本郵便_987654321098.pdf"),
        ("sagawa_20261203_123456789013.jpg", M, "佐川急便/20261203_佐川急便_123456789013.jpg"),
        ("西濃運輸_20261203_1234567890.pdf", M, "西濃運輸/20261203_西濃運輸_1234567890.pdf"),
        ("クロネコ 2026.12.04 451234567803.pdf", M, "ヤマト運輸/20261204_ヤマト運輸_451234567803.pdf"),
        ("日本郵便_20261204_987654321099.pdf", M, "日本郵便/20261204_日本郵便_987654321099.pdf"),
        ("佐川_20261205_123456789014.pdf", M, "佐川急便/20261205_佐川急便_123456789014.pdf"),
        ("ヤマト運輸_20261205_451234567804.pdf", M, "ヤマト運輸/20261205_ヤマト運輸_451234567804.pdf"),
        ("伝票_20261206_555566667777.pdf", X, ""),
        ("福山_20261206_111122223333.pdf", X, ""),
        ("ヤマト_20261207.pdf", X, ""),
        ("ヤマト_451234567805.pdf", X, ""),
        ("ヤマト_20261208_451234567806.pdf", C, ""),
        ("ヤマト_20261208_4512-3456-7806.pdf", C, ""),
        ("佐川_20261209_123456789015.pdf", C, ""),
        ("seino_20261210_1234567891.tiff", M, "西濃運輸/20261210_西濃運輸_1234567891.tiff"),
        ("日本郵便_20261210_9876-5432-1100.pdf", M, "日本郵便/20261210_日本郵便_987654321100.pdf"),
        ("readme.txt", X, ""),
    ]
    assert len(cases) == 20
    for name, _, _ in cases:
        dummy(inp / name, name)
    # 移動先に既にある同名ファイル（前回の仕分け済み分）。上書きしないことの確認用。
    dummy(inp / "佐川急便" / "20261209_佐川急便_123456789015.pdf", "既存の仕分け済み伝票（別内容）")
    write_csv(d / "expected.csv", ["元のファイル名", "期待結果", "期待する新しい名前"], cases)


# ---------------------------------------------------------------- B15
def gen_b15():
    d = fresh("B15")
    rnd = random.Random(15)
    media_req = {"チラシ": ["ロゴ", "メイン画像", "原稿", "地図"], "ポスター": ["ロゴ", "メイン画像", "原稿"],
                 "Webバナー": ["ロゴ", "メイン画像", "原稿"], "カタログ": ["ロゴ", "商品画像", "原稿"]}
    fname = {"ロゴ": ["logo.ai", "ロゴ.png", "logo_white.eps"], "メイン画像": ["メイン画像.psd", "kv.jpg", "main_visual.tif"],
             "原稿": ["原稿.docx", "copy.txt", "原稿_確定.xlsx"], "地図": ["地図.pdf", "map.png"],
             "商品画像": ["商品_01.jpg", "product.zip", "商品画像一式.zip"]}
    projects, submitted, expected = [], [], []
    medias = list(media_req)
    for i in range(1, 51):
        pid = f"P{i:03d}"
        media = medias[i % 4]
        req = list(media_req[media])
        explicit = ""
        if i in (7, 33):  # 必須素材を案件ごとに指定（媒体の既定より優先）
            req = ["ロゴ", "原稿"]
            explicit = "ロゴ;原稿"
        scenario = "充足"
        if i in (3, 11, 19, 27, 41):
            scenario = "不足"
        elif i in (15, 38):
            scenario = "未提出"
        elif i == 22:
            scenario = "空ファイル"
        elif i == 45:
            scenario = "媒体不明"
        if scenario == "媒体不明":
            media = "看板"
        projects.append([pid, f"サンプル案件{i:03d}", media, explicit])
        missing = []
        if scenario == "不足":
            missing = rnd.sample(req, 1 if i != 41 else 2)
        if scenario == "空ファイル":
            missing = [req[0]]
        if scenario != "未提出":
            for kind in req if scenario != "媒体不明" else ["ロゴ", "原稿"]:
                if kind in missing and scenario != "空ファイル":
                    continue
                size = 0 if (scenario == "空ファイル" and kind in missing) else rnd.randint(20_000, 9_000_000)
                submitted.append([pid, f"{pid}_{rnd.choice(fname[kind])}", size])
            if i in (5, 26):  # 種別不明の追加ファイル（判定には影響しない）
                submitted.append([pid, f"{pid}_参考資料.pdf", 12345])
        verdict = {"充足": "充足", "不足": "不足", "未提出": "未提出", "空ファイル": "不足", "媒体不明": "判定不可"}[scenario]
        expected.append([pid, verdict, "・".join(k for k in req if k in missing) if verdict == "不足" else ""])
    projects.append(["P010", "サンプル案件010（重複行）", "チラシ", ""])
    submitted.append(["P999", "P999_logo.ai", 4567])  # 案件一覧にない案件
    write_csv(d / "projects.csv", ["案件ID", "案件名", "媒体", "必須素材"], projects)
    write_csv(d / "submitted.csv", ["案件ID", "ファイル名", "サイズ"], submitted)
    write_csv(d / "expected.csv", ["案件ID", "期待判定", "期待する不足素材"], expected)


# ---------------------------------------------------------------- B17
def gen_b17():
    d = fresh("B17")
    rows, expected = [], []

    def t(day, h=10, m=0):
        return f"2026-12-{day:02d} {h:02d}:{m:02d}"

    def doc(i, name, versions, verdict, pick):
        did = f"DOC{i:03d}"
        for fn, v, ts in versions:
            rows.append([did, name, fn, v, ts])
        expected.append([did, verdict, pick])

    n = 0
    # 通常: v1→v2→v3（20文書）
    for k in range(20):
        n += 1
        base = f"仕様書{n:02d}"
        last = 2 + k % 3
        doc(n, base, [(f"{base}_v{v}.xlsx", f"v{v}", t(1 + v, 9 + k % 8)) for v in range(1, last + 1)], "採用", f"{base}_v{last}.xlsx")
    n += 1; doc(n, "見積条件", [("見積条件_1.9.docx", "1.9", t(3)), ("見積条件_1.10.docx", "1.10", t(5))], "採用", "見積条件_1.10.docx")
    n += 1; doc(n, "手順書", [("手順書_初版.pdf", "初版", t(1)), ("手順書_第2版.pdf", "第2版", t(4)), ("手順書_第3版.pdf", "第3版", t(8))], "採用", "手順書_第3版.pdf")
    n += 1; doc(n, "図面A", [("図面A_rev1.dwg", "", t(2)), ("図面A_rev2.dwg", "", t(6)), ("図面A_rev3.dwg", "", t(9))], "採用", "図面A_rev3.dwg")
    n += 1; doc(n, "価格表", [("価格表_v2.xlsx", "v2", t(3, 9)), ("価格表_v2_再保存.xlsx", "v2", t(3, 15)), ("価格表_v1.xlsx", "v1", t(1))], "採用", "価格表_v2_再保存.xlsx")
    n += 1; doc(n, "提案書", [("提案書_v3_営業.pptx", "v3", t(7, 11)), ("提案書_v3_技術.pptx", "v3", t(7, 11)), ("提案書_v2.pptx", "v2", t(5))], "同順位", "")
    n += 1; doc(n, "議事録", [("議事録_最終.docx", "最終", t(4)), ("議事録_final.docx", "final", t(6))], "版不明", "")
    n += 1; doc(n, "契約草案", [("契約草案_v2.docx", "v2", t(5)), ("契約草案_最新.docx", "", t(10))], "要確認", "契約草案_v2.docx")
    n += 1; doc(n, "工程表", [("工程表_v4.xlsx", "v4", t(3)), ("工程表_v3.xlsx", "v3", t(9))], "要確認", "工程表_v4.xlsx")
    n += 1; doc(n, "ロゴ規定", [("ロゴ規定_Ver.1.0.pdf", "Ver.1.0", t(2)), ("ロゴ規定_Ver.1.1.pdf", "Ver.1.1", t(3))], "採用", "ロゴ規定_Ver.1.1.pdf")
    n += 1; doc(n, "検査基準", [("検査基準_v1.pdf", "v1", t(2)), ("検査基準_v2.pdf", "v2", "")], "採用", "検査基準_v2.pdf")
    write_csv(d / "ledger.csv", ["文書ID", "文書名", "ファイル名", "版", "更新日時"], rows)
    write_csv(d / "expected.csv", ["文書ID", "期待判定", "期待する採用ファイル"], expected)


# ---------------------------------------------------------------- B30
def gen_b30():
    d = fresh("B30")
    rnd = random.Random(30)
    carriers = ["ヤマト運輸", "佐川急便", "日本郵便"]
    recs, expected, files = [], [], []
    for i in range(1, 51):
        sid = f"SH202612{(i - 1) // 10 + 10:02d}-{i:03d}"
        tracking = f"{rnd.randint(10**11, 10**12 - 1)}"
        recs.append([sid, f"ORD-{20000 + i}", carriers[i % 3], tracking, f"2026-12-{(i - 1) // 10 + 10:02d}"])
    tr = {r[0]: r[3] for r in recs}
    ids = [r[0] for r in recs]
    exp = {sid: "添付済" for sid in ids}
    for i, sid in enumerate(ids, 1):
        if i in (8, 17, 29):          # 未添付
            exp[sid] = "未添付"
            continue
        if i == 10:                    # 送り状番号の打ち間違い
            files.append(f"{sid}_{tr[sid][:-1]}{(int(tr[sid][-1]) + 1) % 10}.pdf")
            exp[sid] = "誤紐付け"
            continue
        if i == 20:                    # 隣の出荷の送り状番号を付けてしまった
            files.append(f"{sid}_{tr[ids[20]]}.pdf")
            exp[sid] = "誤紐付け"
            exp[ids[20]] = "誤紐付け"
            continue
        if i == 40:                    # 送り状番号未登録（レコード側）
            files.append(f"{sid}.pdf")
            exp[sid] = "送り状番号未登録"
            continue
        files.append(f"{sid}_{tr[sid]}.pdf")
        if i == 30:                    # 同じ伝票を2回添付
            files.append(f"{sid}_{tr[sid][:4]}-{tr[sid][4:8]}-{tr[sid][8:]}.jpg")
            exp[sid] = "重複添付"
    recs[39][3] = ""
    files += ["SH20261299-999_999988887777.pdf", "scan_0001.pdf"]  # 対応レコードなし / 番号なし
    slips = d / "slips"
    for f in files:
        dummy(slips / f, f)
    write_csv(d / "shipments.csv", ["出荷番号", "注文番号", "配送業者", "送り状番号", "出荷日"], recs)
    write_csv(d / "expected.csv", ["出荷番号", "期待判定"], [[s, exp[s]] for s in ids])
    write_csv(d / "expected_files.csv", ["ファイル名", "期待状態"],
              [["SH20261299-999_999988887777.pdf", "対応レコードなし"], ["scan_0001.pdf", "番号を読み取れない"]])


# ---------------------------------------------------------------- B51
def gen_b51():
    d = fresh("B51")
    mails = d / "mails"
    mails.mkdir()
    expected = []

    def save(n, subject, body, when, *, mid=None, html=None, charset="utf-8", b64=False, html_only=False):
        if html_only:
            msg = MIMEText(html, "html", "utf-8")
        elif html:
            msg = MIMEMultipart("alternative")
            msg.attach(MIMEText(body, "plain", charset))
            msg.attach(MIMEText(html, "html", "utf-8"))
        else:
            msg = MIMEText(body, "plain", charset)
            if b64:
                del msg["Content-Transfer-Encoding"]
                msg.set_payload(base64.b64encode(body.encode(charset)).decode("ascii"))
                msg["Content-Transfer-Encoding"] = "base64"
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = f"order{n:02d}@example.com"
        msg["To"] = "orders@example.jp"
        msg["Date"] = format_datetime(when)
        msg["Message-ID"] = mid or f"<sample-{n:02d}@example.com>"
        (mails / f"mail_{n:02d}.eml").write_bytes(msg.as_bytes())

    def when(h, m=0):
        return dt.datetime(2026, 12, 15, h, m, tzinfo=dt.timezone(dt.timedelta(hours=9)))

    std = lambda no, who, lines, total=None: (
        f"{who} 様\n\nいつもお世話になっております。下記のとおり注文いたします。\n\n注文番号: {no}\nご注文者: {who}\n\n【ご注文内容】\n"
        + "\n".join(lines) + (f"\n\n合計金額: {total:,}円" if total is not None else "") + "\n\nよろしくお願いいたします。\n")
    R = "台帳登録"
    save(1, "ご注文のお知らせ", std("ORD-1001", "サンプル商店", ["- A-100 ボールペン 黒 x 10 @ 120", "- A-101 ボールペン 赤 x 5 @ 120"], 1800), when(9))
    expected.append(["mail_01.eml", R, "ORD-1001", 2])
    save(2, "注文", std("ORD-1002", "テスト工房", ["B-200 クリアファイル A4 × 50 @ 35"]), when(9, 10))
    expected.append(["mail_02.eml", R, "ORD-1002", 1])
    save(3, "注文書送付", std("ORD-1003", "架空物産", ["C-310 | コピー用紙 A4 500枚 | 20 | 480", "C-311 | コピー用紙 A3 500枚 | 4 | 950"]), when(9, 20))
    expected.append(["mail_03.eml", R, "ORD-1003", 2])
    save(4, "発注", std("ORD-1004", "見本商会", ["商品コード: D-400 / 商品名: 付箋 75mm / 数量: 30 / 単価: 150円",
                                              "商品コード: D-401 / 商品名: 付箋 50mm / 数量: 20 / 単価: 110円"]), when(9, 30))
    expected.append(["mail_04.eml", R, "ORD-1004", 2])
    save(5, "ご注文（ISO-2022-JP）", std("ORD-1005", "サンプル商店", ["E-500 ホッチキス x 3 @ 980"]), when(9, 40), charset="iso-2022-jp")
    expected.append(["mail_05.eml", R, "ORD-1005", 1])
    save(6, "ご注文（Base64）", std("ORD-1006", "テスト工房", ["F-600 ガムテープ x 12 @ 210", "F-601 OPPテープ x 12 @ 180"], 4680), when(9, 50), b64=True)
    expected.append(["mail_06.eml", R, "ORD-1006", 2])
    html6 = "<p>注文番号: ORD-1007</p><table><tr><td>G-700</td><td>封筒 長3</td><td>200</td><td>8</td></tr></table>"
    save(7, "ご注文（HTML併用）", std("ORD-1007", "架空物産", ["G-700 封筒 長3 x 200 @ 8"]), when(10), html=html6)
    expected.append(["mail_07.eml", R, "ORD-1007", 1])
    html8 = ("<html><body><p>注文番号：ORD-1008</p><p>ご注文者：見本商会</p><table>"
             "<tr><td>H-800</td><td>のり スティック</td><td>24</td><td>95</td></tr>"
             "<tr><td>H-801</td><td>修正テープ</td><td>10</td><td>260</td></tr></table></body></html>")
    save(8, "ご注文（HTMLのみ）", "", when(10, 10), html=html8, html_only=True)
    expected.append(["mail_08.eml", R, "ORD-1008", 2])
    for k, (no, who, ln) in enumerate([("ORD-1009", "サンプル商店", "J-900 電卓 x 2 @ 1,980"),
                                       ("ORD-1010", "テスト工房", "K-110 USBメモリ 32GB x 5 @ 1,200"),
                                       ("ORD-1011", "架空物産", "L-120 マウス x 8 @ 1,500"),
                                       ("ORD-1012", "見本商会", "M-130 キーボード x 4 @ 3,200")], start=9):
        save(k, "ご注文", std(no, who, [ln]), when(10, 20 + k))
        expected.append([f"mail_{k:02d}.eml", R, no, 1])
    save(13, "Re: 注文（再送）", std("ORD-1002", "テスト工房", ["B-200 クリアファイル A4 × 50 @ 35"]), when(11))
    expected.append(["mail_13.eml", "重複（同一内容）", "ORD-1002", 0])
    save(14, "注文（数量変更）", std("ORD-1003", "架空物産", ["C-310 | コピー用紙 A4 500枚 | 25 | 480", "C-311 | コピー用紙 A3 500枚 | 4 | 950"]), when(11, 10))
    expected.append(["mail_14.eml", "重複（内容差異・要確認）", "ORD-1003", 0])
    save(15, "発注", std("ORD-1004", "見本商会", ["商品コード: D-400 / 商品名: 付箋 75mm / 数量: 30 / 単価: 150円",
                                               "商品コード: D-401 / 商品名: 付箋 50mm / 数量: 20 / 単価: 110円"]), when(9, 30), mid="<sample-04@example.com>")
    expected.append(["mail_15.eml", "重複（同一メール）", "ORD-1004", 0])
    save(16, "納期のお問い合わせ", "お世話になっております。\n先日の件、納期を教えてください。\n", when(11, 30))
    expected.append(["mail_16.eml", "解釈不能", "", 0])
    save(17, "ご注文", std("ORD-1017", "テスト工房", ["N-140 名刺ケース 数量は後ほど連絡します"]), when(11, 40))
    expected.append(["mail_17.eml", "解釈不能", "ORD-1017", 0])
    save(18, "ご注文", "注文番号: ORD-1018\n明細は添付ファイルをご確認ください。\n", when(11, 50))
    expected.append(["mail_18.eml", "解釈不能", "ORD-1018", 0])
    save(19, "ご注文", std("ORD-1019", "架空物産", ["P-150 クリップ x 10 @ 100", "P-151 輪ゴム x 5 @ 200"], 3000), when(12))
    expected.append(["mail_19.eml", "台帳登録（要確認）", "ORD-1019", 2])
    save(20, "ご注文（全角）", "注文番号：ＯＲＤ－１０２０\nご注文者：サンプル商店\n・Ｑ－１６０　ノート　Ａ５　×　１５　＠　２３０\n合計金額：３，４５０円\n", when(12, 10))
    expected.append(["mail_20.eml", R, "ORD-1020", 1])
    write_csv(d / "expected.csv", ["メールファイル", "期待状態", "注文番号", "台帳の明細行数"], expected)


# ---------------------------------------------------------------- B55
def gen_b55():
    d = fresh("B55")
    rnd = random.Random(55)
    lines = ["日時,ライン,ロット,シリアル,判定,不良コード,件数"]
    invalid, totals = [], {}
    names = {"D01": "傷", "D02": "汚れ", "D03": "寸法不良", "D04": "欠け", "D05": "異物混入", "D06": "印字不良"}
    bad_at = {
        12: ("2026-12-15 09:12:00,L1,LOT1215A,SN000012,NG,D02", "項目数"),
        19: ("2026-13-15 09:19:00,L1,LOT1215A,SN000019,OK,,", "日時"),
        27: ("2026-12-15 09:27:00,L2,LOT1215B,SN000027,NG?,D01,1", "判定値"),
        33: ("2026-12-15 09:33:00,L2,LOT1215B,SN000033,NG,,1", "不良コードが空"),
        41: ("2026-12-15 09:41:00,L2,LOT1215B,SN000041,NG,D99,1", "未定義の不良コード"),
        48: ("2026-12-15 09:48:00,L3,LOT1215C,SN000048,NG,D03,abc", "件数"),
        56: ("2026-12-15 09:56:00,L3,LOT1215C,SN000056,NG,D04,0", "件数"),
        63: ("2026-12-15 10:03:00,L3,LOT1215C,SN000063,OK,D01,", "OKなのに不良コード"),
        71: ("2026-12-15 10:11:00,L1,LOT1215A,SN000070,NG,D05,1", "重複行"),
        77: ("2026-12-15 10:17:00;L1;LOT1215A;SN000077;OK;;", "項目数"),
    }
    for i in range(1, 81):
        if i in bad_at:
            raw, why = bad_at[i]
            lines.append(raw)
            invalid.append([i + 1, why])
            continue
        ts = BASE.replace(day=15) + dt.timedelta(minutes=i)
        line_id = f"L{(i - 1) // 27 + 1}"
        lot = f"LOT1215{'ABC'[(i - 1) // 27]}"
        if i == 70:
            lines.append("2026-12-15 10:11:00,L1,LOT1215A,SN000070,NG,D05,1")
            totals["D05"] = totals.get("D05", 0) + 1
            continue
        if rnd.random() < 0.22:
            code = rnd.choice(list(names))
            cnt = rnd.choice([1, 1, 1, 2, 3])
            totals[code] = totals.get(code, 0) + cnt
            lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{line_id},{lot},SN{i:06d},NG,{code},{cnt}")
        else:
            lines.append(f"{ts:%Y-%m-%d %H:%M:%S},{line_id},{lot},SN{i:06d},OK,,")
    assert len(lines) == 81
    (d / "inspection.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_csv(d / "expected.csv", ["不良コード", "不良種別", "期待件数"], [[c, names[c], totals.get(c, 0)] for c in names])
    write_csv(d / "expected_invalid.csv", ["行番号", "理由に含まれる語"], invalid)


# ---------------------------------------------------------------- B59
def gen_b59():
    d = fresh("B59")
    rnd = random.Random(59)
    places = ["本社1F", "本社2F", "本社3F", "物流センター", "営業所"]
    terms, mon, expected = [], [], []
    now = BASE.replace(hour=6)
    units = ["{gb:.1f}GB", "{gb:.2f} GB", "{mb:.0f}MB", "{tb:.4f}TB", "{gb:.2f}GiB", "{tb:.4f}T"]

    def fmt(gb, style):
        return style.format(gb=gb, mb=gb * 1024, tb=gb / 1024)

    for i in range(1, 61):
        tid = f"PC{i:03d}"
        crit = "15" if i in (1, 2) else ""
        terms.append([tid, f"端末{i:03d}", places[i % 5], "", crit])
        if i in (13, 37, 58):
            expected.append([tid, "-", "未取得"])
            continue
        if i == 44:  # 取得失敗のみ
            mon.append([tid, f"{now:%Y-%m-%d %H:%M}", "C:", "N/A", "N/A"])
            expected.append([tid, "-", "未取得"])
            continue
        if i == 51:  # 単位なしの値だけ
            mon.append([tid, f"{now:%Y-%m-%d %H:%M}", "C:", "256", "40"])
            expected.append([tid, "-", "未取得"])
            continue
        drives = ["C:"] + (["D:"] if i % 3 == 0 else [])
        for drv in drives:
            total = rnd.choice([237.0, 475.0, 931.0]) if drv == "C:" else 1863.0
            pct = rnd.uniform(25, 80)
            verdict = "正常"
            if i in (5, 22) and drv == "C:":
                pct, verdict = 6.0, "危険"
            elif i in (9, 30, 48) and drv == "C:":
                pct, verdict = 15.0, "注意"
            elif i == 1 and drv == "C:":
                pct, verdict = 12.0, "危険"  # 端末別の危険閾値15%
            elif i == 2 and drv == "C:":
                pct, verdict = 16.0, "注意"
            elif i == 17 and drv == "C:":
                total, pct, verdict = 40.0, 11.0, "危険"  # 4.4GB < 5GB
            elif i == 26 and drv == "C:":
                verdict = "取得遅延"
            free = total * pct / 100
            style = units[(i + len(drv)) % len(units)]
            ts = now - dt.timedelta(days=3) if (i == 26 and drv == "C:") else now - dt.timedelta(minutes=i)
            if i % 7 == 0:  # 古い記録も残っている（最新を採用すること）
                mon.append([tid, f"{(ts - dt.timedelta(days=1)):%Y-%m-%d %H:%M}", drv, fmt(total, style), fmt(total * 0.02, style)])
            mon.append([tid, f"{ts:%Y-%m-%d %H:%M}", drv, fmt(total, style), fmt(free, style)])
            expected.append([tid, drv, verdict])
    mon.append(["PC060", f"{now:%Y-%m-%d %H:%M}", "E:", "100GB", "120GB"])  # 空きが総容量超え（不正）
    mon.append(["PC999", f"{now:%Y-%m-%d %H:%M}", "C:", "237GB", "100GB"])  # 端末一覧にない
    rnd.shuffle(mon)
    write_csv(d / "terminals.csv", ["端末ID", "端末名", "設置場所", "注意閾値%", "危険閾値%"], terms)
    write_csv(d / "monitor.csv", ["端末ID", "取得日時", "ドライブ", "総容量", "空き容量"], mon)
    write_csv(d / "expected.csv", ["端末ID", "ドライブ", "期待判定"], expected)


# ---------------------------------------------------------------- B60
def gen_b60():
    d = fresh("B60")
    targets, lines, expected = [], [], []
    ids = [f"SRV{i:02d}" for i in range(1, 15)] + ["NAS01", "NAS02", "DB01", "DB02", "WEEKLY01", "PC-ARCHIVE"]
    for tid in ids:
        targets.append([tid, f"{tid} バックアップ", "7" if tid == "WEEKLY01" else ""])
    fmt_a = lambda ts, t, s: f"{ts:%Y-%m-%d %H:%M:%S} [INFO] job={t}-daily target={t} status={s}"
    fmt_b = lambda ts, t, s: f"{ts:%Y/%m/%d %H:%M:%S},{t},{'バックアップ完了' if s == 'SUCCESS' else 'バックアップ失敗'}"
    fmt_c = lambda ts, t, s: f"{ts:%Y-%m-%dT%H:%M:%S} {t} backup {'COMPLETED' if s == 'SUCCESS' else 'FAILED: disk full'}"
    fmts = [fmt_a, fmt_b, fmt_c]
    day = lambda n, h=2: dt.datetime(2026, 12, n, h, 0, 0)
    events = []
    for k, tid in enumerate(ids[:12]):          # 正常: 14〜16日に成功
        for n in (14, 15, 16):
            events.append((day(n, 1 + k % 4), tid, "SUCCESS", fmts[k % 3]))
    events += [(day(13), "SRV13", "SUCCESS", fmt_a), (day(14), "SRV13", "FAILED", fmt_a),
               (day(15), "SRV13", "FAILED", fmt_a), (day(16), "SRV13", "FAILED", fmt_a)]  # 期限超過
    events += [(day(15), "SRV14", "FAILED", fmt_c), (day(16), "SRV14", "FAILED", fmt_c)]   # 失敗のみ
    events += [(day(15), "NAS01", "SUCCESS", fmt_b), (day(16), "NAS01", "FAILED", fmt_b)]  # 直近失敗
    events += [(day(10, 3), "WEEKLY01", "SUCCESS", fmt_a)]                                  # 許容7日で正常
    events += [(day(16, 4), "DB01", "SUCCESS", fmt_c), (day(15, 4), "DB01", "SUCCESS", fmt_c)]
    events += [(day(16, 5), "DB02", "SUCCESS", fmt_b)]
    for ts, tid, s, f in events:
        lines.append(f(ts, tid, s))
    lines.append(f"{day(16, 0):%Y-%m-%d %H:%M:%S} [INFO] job=DB02-daily target=DB02 status=STARTED")
    lines += ["バックアップ処理を開始します", f"{day(16, 6):%Y-%m-%d %H:%M:%S} [INFO] job=SRV01-daily target=SRV01 status=PENDING",
              f"{day(16, 6):%Y-%m-%d %H:%M:%S} [INFO] job=OLD-SRV-daily target=OLD-SRV status=SUCCESS",
              "2026-12-16 07:00:00 定期点検メッセージ"]
    lines.sort(key=lambda s: s[:19].replace("/", "-").replace("T", " "))
    while len(lines) < 60:
        lines.append(fmt_a(day(16, 7), "DB01", "SUCCESS"))
    assert len(lines) == 60, len(lines)
    (d / "backup.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    exp = {t: "正常" for t in ids}
    exp.update({"SRV13": "期限超過", "SRV14": "失敗のみ", "NAS01": "直近失敗", "NAS02": "記録なし", "PC-ARCHIVE": "記録なし"})
    write_csv(d / "targets.csv", ["対象ID", "対象名", "許容日数"], targets)
    write_csv(d / "expected.csv", ["対象ID", "期待判定"], [[t, exp[t]] for t in ids])


# ---------------------------------------------------------------- 受付（9業務の入力を1つのフォルダに混在）
def gen_intake():
    """ある日に届いたメール・書類・伝票・データを1つの受付フォルダにまとめたサンプル。
    アプリは中身を見て振り分ける。正解（受付サンプル_expected.csv）は各業務サンプルの意図から作る。"""
    d = fresh("受付サンプル")
    box = d / "受付フォルダ"
    expected = []

    def put(src: Path, sub: str, kind: str):
        dst = box / sub / src.relative_to(src.parents[0] if src.is_file() else src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        expected.append([str(Path("受付フォルダ") / sub / src.name).replace("\\", "/"), kind])

    for f in sorted((ROOT / "B51" / "mails").iterdir()):
        put(f, "メール", "注文メール")
    b08 = {r[0]: r[1] for r in csv.reader(open(ROOT / "B08" / "expected.csv", encoding="utf-8-sig")) if r[0] != "元のファイル名"}
    for name in b08:
        kind = "一時ファイル" if name in ("Thumbs.db", "~$見積書_A商事.xlsx") else \
            "未分類" if name in ("memo.txt", "打合せメモ_A商事_20261212.pdf") else "書類"
        put(ROOT / "B08" / "input" / name, "書類", kind)
    for f in sorted((ROOT / "B30" / "slips").iterdir()):
        put(f, "配送伝票", "未分類" if f.name == "scan_0001.pdf" else "照合用の配送伝票")
    b56 = [r[0] for r in csv.reader(open(ROOT / "B56" / "expected.csv", encoding="utf-8-sig")) if r[0] != "元のファイル名"]
    for name in b56:
        kind = "未分類" if name in ("伝票_20261206_555566667777.pdf", "福山_20261206_111122223333.pdf", "readme.txt") else "配送伝票"
        put(ROOT / "B56" / "input" / name, "配送伝票", kind)
    existing = ROOT / "B56" / "input" / "佐川急便" / "20261209_佐川急便_123456789015.pdf"
    (box / "配送伝票" / "佐川急便").mkdir(parents=True, exist_ok=True)
    shutil.copy2(existing, box / "配送伝票" / "佐川急便" / existing.name)
    expected.append(["受付フォルダ/配送伝票/佐川急便/" + existing.name, "配送伝票"])
    for src, kind in [("B15/projects.csv", "案件一覧"), ("B15/submitted.csv", "提出物一覧"), ("B17/ledger.csv", "版管理台帳"),
                      ("B30/shipments.csv", "配送レコード"), ("B55/inspection.log", "検品ログ"), ("B59/terminals.csv", "端末一覧"),
                      ("B59/monitor.csv", "監視データ"), ("B60/targets.csv", "バックアップ対象一覧"), ("B60/backup.log", "バックアップログ")]:
        put(ROOT / src, "データ", kind)
    write_csv(d / "受付サンプル_expected.csv", ["ファイル", "期待する種類"], expected)


if __name__ == "__main__":
    for g in (gen_b08, gen_b56, gen_b15, gen_b17, gen_b30, gen_b51, gen_b55, gen_b59, gen_b60, gen_intake):
        g()
        print("generated", g.__name__[4:].upper())
