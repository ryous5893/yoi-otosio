"""計測キット: 実際の時間計測に使う入力データ・手順書・記録用紙をまとめて用意する。

    python -m fileflow kit                 デスクトップに「計測キット」を作る
    python -m fileflow kit --reset         入力データだけを初期状態に戻す（計測記録は残す）

計測の開始は「データを入れ始めた瞬間」（アプリならパスを入力し始めたとき、現行なら元データを開き始めたとき）。
"""
from __future__ import annotations

import csv
import os
import shutil
import sys
from pathlib import Path

from .savings import BASELINE

SAMPLE_ROOT = Path(__file__).resolve().parent.parent / "samples"
REPO_ROOT = SAMPLE_ROOT.parent
RUNS = 3  # 業務・区分ごとの計測回数（記録用紙の行数）

# 業務 → [(入力欄の名前, 画面の項目名, samples からの相対パス)]
INPUTS = {
    "B08": [("source", "対象フォルダ", "B08/input")],
    "B15": [("projects", "案件一覧CSV", "B15/projects.csv"), ("submitted", "提出物（CSV一覧またはフォルダ）", "B15/submitted.csv")],
    "B17": [("ledger", "版管理台帳CSV", "B17/ledger.csv")],
    "B30": [("shipments", "配送レコードCSV", "B30/shipments.csv"), ("slips", "伝票フォルダまたは一覧CSV", "B30/slips")],
    "B51": [("mail_dir", "メール（.eml のフォルダまたはファイル）", "B51/mails")],
    "B55": [("log", "検品ログ（ファイルまたはフォルダ）", "B55/inspection.log")],
    "B56": [("source", "対象フォルダ", "B56/input")],
    "B59": [("terminals", "端末一覧CSV", "B59/terminals.csv"), ("monitor", "監視データ（CSVまたはフォルダ）", "B59/monitor.csv")],
    "B60": [("targets", "対象一覧CSV", "B60/targets.csv"), ("log", "バックアップログ（ファイルまたはフォルダ）", "B60/backup.log")],
}
# 完了条件（AGENTS.md「業務別の計測範囲と確認項目」）
CHECKS = {
    "B08": "全件のファイル名と件数を確認した。同名ファイルが上書きされていないことを確認した",
    "B15": "案件ごとの必須素材と提出済み素材を突合し、不足の判定を確認して保存した",
    "B17": "文書ごとの最新版と、同順位・版不明の扱いを確認して保存した",
    "B30": "配送レコードと伝票ファイルの対応、未添付・誤紐付けを確認して保存した",
    "B51": "台帳の注文番号・明細・重複・解釈できないメールを確認して保存した",
    "B55": "不良種別・件数と、不正なログ行の扱いを確認して保存した",
    "B56": "全件の名前・振り分け先・件数を確認した。同名・振り分け先不明の扱いを確認した",
    "B59": "端末別の空き容量・単位・閾値判定と、取得できていない端末を確認して保存した",
    "B60": "最終成功日と、失敗のみ・記録なしの表示を確認して保存した",
}
MOVES_FILES = {"B08", "B56"}


def default_kit_dir() -> Path:
    desktop = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
    return (desktop if desktop.is_dir() else Path.home()) / "計測キット"


def _folder(task: str) -> str:
    return f"{task}_{BASELINE[task][0]}" if task in BASELINE else "受付_9業務まとめて"


def _copy_inputs(kit: Path) -> None:
    for task, inputs in INPUTS.items():
        dst = kit / _folder(task) / "入力データ"
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True)
        for _, _, rel in inputs:
            src = SAMPLE_ROOT / rel
            (shutil.copytree if src.is_dir() else shutil.copy2)(src, dst / src.name)
    dst = kit / _folder("受付") / "入力データ"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    shutil.copytree(SAMPLE_ROOT / "受付サンプル" / "受付フォルダ", dst / "受付フォルダ")


def _guide(task: str, kit: Path) -> str:
    name, unit, count, base = BASELINE[task]
    data = kit / _folder(task) / "入力データ"
    lines = [f"{task} {name}（処理単位: {unit}、業務一覧の現行 {base} 秒/回、月 {count} 回）", "",
             "■ 入れるデータ（このフォルダの「入力データ」の中）"]
    for _, label, rel in INPUTS[task]:
        lines.append(f"  {label}: {data / Path(rel).name}")
    lines += ["",
              "■ アプリで測る（区分: 導入後）",
              "  0. アプリを開き、「業務を指定して実行」タブで " + task + " を選んでおく（ここまでは計測に含めない）",
              "  1. 【スタート】入力欄にデータを入れ始めた瞬間",
              "     ※ エクスプローラーでファイル・フォルダを Shift+右クリック →「パスとしてコピー」→ 入力欄に貼り付け",
              ("  2. 「プレビュー」で改名案を確認 →「確認して実行」" if task in MOVES_FILES else "  2. 「実行して保存」を押す"),
              "  3. 要確認（黄色・赤）の明細を目で確認する。必要なら直して再実行",
              "  4. 【ストップ】次を満たしたとき: " + CHECKS[task],
              "",
              "■ 今までのやり方で測る（区分: 現行）",
              "  1. 【スタート】入力データのファイルを開き始めた瞬間",
              "  2. 今までどおり手作業で処理する",
              "  3. 【ストップ】次を満たしたとき: " + CHECKS[task],
              "",
              "■ 記録",
              "  計測キットの「計測記録.csv」の該当行の「秒」に書く（Excel で開いてよい）。",
              "  手直しや例外対応があった回は「条件メモ」に書く。最初の設定やわざと失敗させた試験は区分を「初回設定」「異常系」にした行を追加する。"]
    if task in MOVES_FILES:
        lines += ["", "■ 注意",
                  "  この業務はファイルの名前や場所が変わります。1回測るごとに「入力データを元に戻す.bat」を実行してから次を測ってください。"]
    return "\n".join(lines) + "\n"


def _intake_guide(kit: Path) -> str:
    box = kit / _folder("受付") / "入力データ" / "受付フォルダ"
    return "\n".join([
        "受付（9業務まとめて）の計測 — 業務別の計測とは別に記録します（業務ID は「受付」）", "",
        "■ 入れるデータ", f"  受付フォルダ: {box}", "",
        "■ アプリで測る（区分: 導入後）",
        "  0. アプリを開き、「受付」タブを表示しておく（ここまでは計測に含めない）",
        "  1. 【スタート】「取り込む」欄にフォルダのパスを入れ始めた瞬間",
        "  2. 「取り込んでプレビュー」→ 振り分け結果・業務ごとの結果・要確認一覧を確認",
        "  3. 「確定して実行」",
        "  4. 【ストップ】出力フォルダに9業務の結果が保存されたことを確認したとき", "",
        "■ 注意",
        "  ファイルが動くので、1回測るごとに「入力データを元に戻す.bat」を実行してください。", ""])


def _readme(kit: Path) -> str:
    return "\n".join([
        "計測キット（ファイル受付・処理アプリ）", "",
        "1. 業務ごとのフォルダ（B08_… など）の「手順.txt」を読み、その中の「入力データ」を使って測ります。",
        "2. 計測の開始は「データを入れ始めた瞬間」です。アプリを開く・業務を選ぶところまでは含めません。",
        "   終了は、手順.txt の【ストップ】の条件（確認して保存まで）を満たしたときです。",
        f"3. 同じ業務を「現行（今までのやり方）」と「導入後（アプリ）」でそれぞれ {RUNS} 回測り、計測記録.csv の「秒」に書きます。",
        "4. B08・B56・受付はファイルが動きます。1回ごとに「入力データを元に戻す.bat」を実行してください（計測記録は消えません）。",
        "5. 全部書けたら「集計する.bat」をダブルクリックします。月間削減見込みの表が「集計結果.md」に出ます（PR に貼れます）。", "",
        "月間削減見込み（時間） = (業務一覧の現行平均秒 − 導入後の平均秒) × 月間回数 ÷ 3600", ""])


def _bat(body: str) -> str:
    text = "@echo off\nchcp 65001 >nul\n" + body
    return text.replace("\n", "\r\n")


def make_kit(dest: Path | None = None, reset: bool = False) -> Path:
    kit = Path(dest) if dest else default_kit_dir()
    if not SAMPLE_ROOT.is_dir():
        raise ValueError(f"サンプルフォルダが見つかりません: {SAMPLE_ROOT}")
    if reset:
        if not (kit / "計測記録.csv").exists():
            raise ValueError(f"計測キットが見つかりません: {kit}")
        _copy_inputs(kit)
        return kit
    if kit.exists():
        raise ValueError(f"既にあります（上書きしません）: {kit}　入力データだけ戻すときは --reset を付けてください")
    kit.mkdir(parents=True)
    _copy_inputs(kit)
    for task in INPUTS:
        (kit / _folder(task) / "手順.txt").write_text(_guide(task, kit), encoding="utf-8-sig")
    (kit / _folder("受付") / "手順.txt").write_text(_intake_guide(kit), encoding="utf-8-sig")
    (kit / "はじめにお読みください.txt").write_text(_readme(kit), encoding="utf-8-sig")
    with open(kit / "計測記録.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["業務ID", "区分", "回", "秒", "計測日", "計測者", "条件メモ"])
        for task in INPUTS:
            for kind in ("現行", "導入後"):
                for n in range(1, RUNS + 1):
                    w.writerow([task, kind, n, "", "", "", ""])
        for n in range(1, RUNS + 1):
            w.writerow(["受付", "導入後", n, "", "", "", ""])
    py = sys.executable or "python"
    (kit / "入力データを元に戻す.bat").write_bytes(_bat(
        f'cd /d "{REPO_ROOT}"\n"{py}" -m fileflow kit --reset --dest "%~dp0."\n'
        "echo 入力データを初期状態に戻しました（計測記録.csv はそのままです）。\npause\n").encode("utf-8"))
    (kit / "集計する.bat").write_bytes(_bat(
        f'cd /d "{REPO_ROOT}"\n"{py}" -m fileflow savings "%~dp0計測記録.csv" > "%~dp0集計結果.md"\n'
        'type "%~dp0集計結果.md"\necho.\necho 集計結果.md に保存しました。\npause\n').encode("utf-8"))
    return kit
