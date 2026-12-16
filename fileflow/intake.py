"""受付: フォルダ・ファイル・メールをまとめて取り込み、形式ごとに処理へ振り分けて一度に実行する。

1. 振り分け（classify）: 受付フォルダの全ファイルを見て、種類と担当業務を決める。
   - .eml → 注文メール（B51）
   - CSV は列名で判定（案件一覧・提出物一覧・版管理台帳・配送レコード・端末一覧・監視データ・バックアップ対象一覧）
   - ログは中身で判定（検品ログ OK/NG → B55、バックアップログ → B60）
   - 出荷番号（配送レコードにある番号・同じ書式の番号）や登録済みの送り状番号を含むファイル → 添付漏れ検査（B30）
   - 配送業者名を含むファイル → 配送伝票の改名・仕分け（B56）
   - 書類種別を含むファイル → 書類の改名（B08）
   - どれにも当たらないファイルは「未分類」として理由つきで残す（動かさない）
2. ジョブ作成（build_jobs）: 業務ごとに必要な入力が揃っているかを確認し、揃わない業務は理由を示して実行しない。
3. 実行（run_intake）: プレビュー（何も変更しない）→ 確定して実行（改名・移動と結果の保存）。
   受付1回が履歴の1行になり、各業務の実行はその内訳として記録される。
   出力は受付ごとに1つのフォルダへまとめる（業務別のサブフォルダ＋受付一覧・要確認一覧）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .runner import STATUS_LABELS, TASK_ORDER, RunError, Runner
from .tasks import REGISTRY
from .tasks.base import ERROR, OK, SKIP, WARN, Item
from .tasks.renamer import load_rules
from .util import nfkc, read_csv, read_text, unique_dir, write_csv

SKIP_DIRS = {"fileflow_data", "__pycache__", ".git", "node_modules"}
SYSTEM_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}
MAX_DEPTH = 4

# 種類 → (業務, パラメータ名, 複数可)
ROLES = {
    "注文メール": ("B51", "mail_dir", True),
    "案件一覧": ("B15", "projects", False),
    "提出物一覧": ("B15", "submitted", False),
    "版管理台帳": ("B17", "ledger", False),
    "配送レコード": ("B30", "shipments", False),
    "照合用の配送伝票": ("B30", "slips", True),
    "検品ログ": ("B55", "log", True),
    "端末一覧": ("B59", "terminals", False),
    "監視データ": ("B59", "monitor", True),
    "バックアップ対象一覧": ("B60", "targets", False),
    "バックアップログ": ("B60", "log", True),
    "書類": ("B08", "source", True),
    "配送伝票": ("B56", "source", True),
}
CSV_SIGNATURES = [
    ("案件一覧", ("案件ID", "媒体")),
    ("提出物一覧", ("案件ID", "ファイル名")),
    ("版管理台帳", ("文書ID", "版")),
    ("配送レコード", ("出荷番号", "送り状番号")),
    ("端末一覧", ("端末ID", "端末名")),
    ("監視データ", ("端末ID", "空き容量")),
    ("バックアップ対象一覧", ("対象ID",)),
]
# 業務ごとの設定項目（画面の「設定」→ 各業務のパラメータ）
SETTING_MAP = {
    "on_conflict": ["B08", "B56"],
    "warn_pct": ["B59"], "crit_pct": ["B59"], "crit_gb": ["B59"], "stale_hours": ["B59"],
    "max_age_days": ["B60"],
}


@dataclass
class FileEntry:
    path: Path
    rel: str
    kind: str                       # 種類（ROLES のキー、または 未分類 / 一時ファイル）
    tasks: list[str] = field(default_factory=list)
    reason: str = ""
    size: int = 0
    mtime_ns: int = 0

    def to_dict(self) -> dict:
        return {"path": str(self.path), "rel": self.rel, "kind": self.kind, "tasks": self.tasks,
                "reason": self.reason, "size": self.size}


# ------------------------------------------------------------------ 振り分け
def _scan(paths: list[str]) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            items = [(p, p.name)]
        elif p.is_dir():
            items = []
            for dirpath, dirnames, filenames in os.walk(p):
                depth = len(Path(dirpath).relative_to(p).parts)
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and depth < MAX_DEPTH)
                for f in sorted(filenames):
                    fp = Path(dirpath) / f
                    items.append((fp, str(fp.relative_to(p.parent))))
        else:
            raise ValueError(f"見つかりません: {raw}")
        for fp, rel in items:
            key = os.path.normcase(os.path.abspath(fp))
            if key not in seen:
                seen.add(key)
                out.append((fp, rel))
    return out


def _csv_header(path: Path) -> list[str]:
    try:
        text, _ = read_text(path)
    except (OSError, ValueError):
        return []
    first = next((l for l in text.splitlines() if l.strip()), "")
    return [nfkc(c) for c in first.split(",")]


def _log_kind(path: Path) -> str:
    try:
        text, _ = read_text(path)
    except (OSError, ValueError):
        return ""
    head = nfkc("\n".join(text.splitlines()[:40])).upper()
    if re.search(r",(OK|NG),", head):
        return "検品ログ"
    if "BACKUP" in head or "バックアップ" in head or "STATUS=" in head:
        return "バックアップログ"
    return ""


def _alias_hit(name: str, rule_field: dict) -> bool:
    low = nfkc(os.path.splitext(name)[0]).lower()
    for aliases in rule_field["map"].values():
        for a in aliases:
            a = nfkc(a).lower()
            if a.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low):
                    return True
            elif a in low:
                return True
    return False


def _id_pattern(ids: set[str]) -> re.Pattern | None:
    """配送レコードの出荷番号から書式を推定する（SH20261201-001 → SH\\d{8}-\\d{3}）。"""
    shapes = {re.sub(r"\d+", lambda m: rf"\d{{{len(m.group())}}}", re.escape(i)) for i in ids if i}
    if not shapes:
        return None
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(sorted(shapes)) + r")(?![A-Za-z0-9])", re.I)


def classify(paths: list[str]) -> list[FileEntry]:
    files = _scan(paths)
    doc_rules = next(f for f in load_rules("B08")["fields"] if f["type"] == "alias")
    slip_rules = load_rules("B56")
    carrier_rules = next(f for f in slip_rules["fields"] if f["type"] == "alias")
    doc_exts = {e.lower() for e in load_rules("B08")["extensions"]} | {".jpeg"}
    slip_exts = {e.lower() for e in slip_rules["extensions"]} | {".jpeg"}

    entries: list[FileEntry] = []
    pending: list[FileEntry] = []
    ship_ids: set[str] = set()
    trackings: set[str] = set()
    for fp, rel in files:
        st = fp.stat()
        e = FileEntry(fp, rel, "未分類", size=st.st_size, mtime_ns=st.st_mtime_ns)
        entries.append(e)
        name, ext = fp.name, fp.suffix.lower()
        if name.lower() in SYSTEM_FILES or name.startswith(("~$", ".")):
            e.kind, e.reason = "一時ファイル", "一時ファイル・システムファイルのため対象外"
        elif ext == ".eml":
            e.kind = "注文メール"
        elif ext == ".csv":
            header = _csv_header(fp)
            kind = next((k for k, cols in CSV_SIGNATURES if all(c in header for c in cols)), "")
            if not kind and _log_kind(fp):
                kind = _log_kind(fp)
            if kind:
                e.kind = kind
                if kind == "配送レコード":
                    for r in read_csv(fp):
                        ship_ids.add(nfkc(r.get("出荷番号", "")))
                        trackings.add(re.sub(r"\D", "", nfkc(r.get("送り状番号", ""))))
            else:
                e.reason = "列名から種類を判定できないCSV"
        elif ext in (".log", ".txt", ".tsv"):
            kind = _log_kind(fp)
            if kind:
                e.kind = kind
            else:
                e.reason = "検品ログ・バックアップログのどちらの形式でもないテキストファイル"
        else:
            pending.append(e)
    trackings.discard("")
    id_pat = _id_pattern(ship_ids)
    for e in pending:  # ファイル名で判定する（伝票・書類）
        name, ext = e.path.name, e.path.suffix.lower()
        stem = nfkc(e.path.stem)
        tokens = {t.replace("-", "") for t in re.split(r"[_\s()\[\]]+", stem) if re.fullmatch(r"\d[\d\-]*\d", t)}
        has_ship = bool(id_pat and id_pat.search(stem))
        has_track = bool(tokens & trackings)
        if ext in slip_exts and (has_ship or has_track):
            e.kind = "照合用の配送伝票"
            if has_track and not has_ship and ext in slip_exts and _alias_hit(name, carrier_rules):
                e.tasks = ["B30", "B56"]  # 業者名つき・登録済みの送り状番号 → 照合と仕分けの両方
        elif ext in slip_exts and _alias_hit(name, carrier_rules):
            e.kind = "配送伝票"
        elif ext in doc_exts and _alias_hit(name, doc_rules):
            e.kind = "書類"
        elif ext in slip_exts and any(10 <= len(t) <= 14 for t in tokens) and not trackings:
            e.reason = "送り状番号らしき番号がありますが、照合する配送レコードCSVが受付にありません"
        elif ext in slip_exts | doc_exts:
            e.reason = "配送業者名・書類種別・出荷番号のいずれも読み取れません（振り分け先不明）"
        else:
            e.reason = f"対象外の拡張子です（{ext or '拡張子なし'}）"
    for e in entries:
        if e.kind in ROLES and not e.tasks:
            e.tasks = [ROLES[e.kind][0]]
    return entries


# ------------------------------------------------------------------ ジョブ作成
REQUIRED = {
    "B15": ["projects", "submitted"], "B17": ["ledger"], "B30": ["shipments", "slips"], "B51": ["mail_dir"],
    "B55": ["log"], "B59": ["terminals", "monitor"], "B60": ["targets", "log"], "B08": ["source"], "B56": ["source"],
}
PARAM_LABEL = {
    "projects": "案件一覧CSV", "submitted": "提出物一覧CSV", "ledger": "版管理台帳CSV", "shipments": "配送レコードCSV",
    "slips": "照合する配送伝票", "mail_dir": ".eml", "log": "ログ", "terminals": "端末一覧CSV", "monitor": "監視データCSV",
    "targets": "バックアップ対象一覧CSV", "source": "対象ファイル",
}


def build_jobs(entries: list[FileEntry], settings: dict | None = None) -> tuple[list[dict], list[Item]]:
    settings = settings or {}
    gathered: dict[str, dict[str, list[FileEntry]]] = {}
    for e in entries:
        for t in e.tasks:
            param = "source" if t in ("B08", "B56") else ROLES[e.kind][1]
            gathered.setdefault(t, {}).setdefault(param, []).append(e)
    jobs, notes = [], []
    for task in TASK_ORDER:
        if task not in gathered:
            continue
        got = gathered[task]
        missing = [p for p in REQUIRED[task] if p not in got]
        name = REGISTRY[task].name
        if missing:
            n = sum(len(v) for v in got.values())
            msg = f"{'・'.join(PARAM_LABEL[p] for p in missing)}がないため実行しません（取り込んだ関連ファイル {n} 件）"
            notes.append(Item(WARN, "入力不足", f"{task} {name}", "", msg))
            for v in got.values():
                for e in v:
                    e.reason = (e.reason + "／" if e.reason else "") + f"{task}: {msg}"
            continue
        params: dict = {}
        for param, es in got.items():
            multi = param == "source" or ROLES[es[0].kind][2]
            if multi:
                params[param] = [str(e.path) for e in es]
            else:
                params[param] = str(es[0].path)
                if len(es) > 1:
                    notes.append(Item(WARN, "複数の候補", f"{task} {name}", es[0].rel,
                                      f"{PARAM_LABEL[param]}が {len(es)} 件あるため先頭を使用: " + ", ".join(x.rel for x in es)))
        for key, tasks in SETTING_MAP.items():
            if task in tasks and settings.get(key) not in (None, ""):
                params[key] = settings[key]
        if task == "B59" and settings.get("as_of"):
            params["as_of"] = settings["as_of"]
        if task == "B60" and settings.get("as_of"):
            params["as_of"] = settings["as_of"]
        jobs.append({"task": task, "name": name, "params": params, "files": sum(len(v) for v in got.values())})
    return jobs, notes


def intake_fingerprint(entries: list[FileEntry], settings: dict) -> str:
    raw = json.dumps([[str(e.path), e.size, e.mtime_ns, e.kind, e.tasks] for e in entries] + [settings],
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ 実行
def run_intake(runner: Runner, paths: list[str], mode: str = "preview", settings: dict | None = None,
               confirm: dict | None = None) -> dict:
    """受付1回分を実行する。mode='run' のときは、プレビューで返した照合値（confirm）が必要。"""
    settings = {k: v for k, v in (settings or {}).items() if v not in (None, "")}
    paths = [p for p in (paths or []) if str(p).strip()]
    if not paths:
        raise ValueError("取り込むフォルダまたはファイルを指定してください")
    if mode not in ("preview", "run"):
        raise ValueError(f"mode は preview / run です: {mode}")
    parent = runner.history.start("INTAKE", mode, {"paths": paths, "settings": settings})
    t0 = time.perf_counter()
    out_dir: Path | None = None
    try:
        entries = classify(paths)
        jobs, notes = build_jobs(entries, settings)
        fp = intake_fingerprint(entries, settings)
        if mode == "run":
            confirm = confirm or {}
            if confirm.get("intake") != fp:
                raise ValueError("プレビュー後に受付フォルダの中身または設定が変わりました。もう一度プレビューしてください"
                                 f"（指定: {confirm.get('intake')} / 現在: {fp}）")
            out_dir = unique_dir(runner.output_root, f"intake{parent:05d}_受付")
        results = []
        fingerprints = {"intake": fp}
        for job in jobs:
            task = job["task"]
            sub = out_dir / f"{task}_{job['name']}" if out_dir else None
            try:
                r = runner.execute(task, job["params"], mode, fingerprint=(confirm or {}).get(task),
                                   batch_id=f"intake-{parent}", out_dir=sub)
                if r.get("fingerprint"):
                    fingerprints[task] = r["fingerprint"]
                results.append({**r, "name": job["name"], "files": job["files"]})
            except RunError as e:
                results.append({"task": task, "name": job["name"], "run_id": e.run_id, "status": "error",
                                "status_label": STATUS_LABELS["error"], "error": str(e.cause), "summary": {},
                                "items": [], "tables": [], "outputs": [], "files": job["files"]})
        result = _finish(runner, parent, mode, entries, notes, results, fingerprints, out_dir, t0)
        result["paths"] = paths
        return result
    except Exception as e:
        runner.history.finish(parent, "error", error=f"{type(e).__name__}: {e}", elapsed_sec=round(time.perf_counter() - t0, 3),
                              output_dir=str(out_dir) if out_dir else None)
        raise RunError(parent, e) from e


def _finish(runner, parent, mode, entries, notes, results, fingerprints, out_dir, t0) -> dict:
    # 受付記録: ファイルごとの振り分け結果
    file_items = []
    for e in entries:
        if e.kind == "一時ファイル":
            file_items.append(Item(SKIP, "対象外", e.rel, "", e.reason))
        elif e.kind == "未分類":
            file_items.append(Item(WARN, "未分類", e.rel, "", e.reason))
        else:
            file_items.append(Item(OK, e.kind, e.rel, "・".join(e.tasks), e.reason))
    # 要確認一覧: 受付で生じたものと各業務の要確認をまとめる
    review = [{"task": "受付", "name": "受付・振り分け", **i.to_dict()} for i in notes + [x for x in file_items if x.level == WARN]]
    for r in results:
        if r["status"] == "error":
            review.append({"task": r["task"], "name": r["name"], "level": ERROR, "status": "実行エラー",
                           "source": "", "target": "", "message": r.get("error", "")})
        for i in r["items"]:
            if i["level"] in (WARN, ERROR):
                review.append({"task": r["task"], "name": r["name"], **i})
    statuses = {r["status"] for r in results}
    if "error" in statuses or "partial" in statuses:
        status = "partial"
    elif "review" in statuses or review:
        status = "review"
    else:
        status = "success"
    counts: dict[str, int] = {}
    for e in entries:
        counts[e.kind] = counts.get(e.kind, 0) + 1
    summary = {
        "取り込んだファイル数": len(entries),
        "振り分け済み": sum(1 for e in entries if e.tasks),
        "未分類": counts.get("未分類", 0),
        "対象外（一時ファイル）": counts.get("一時ファイル", 0),
        "実行した業務": [f"{r['task']} {r['name']}" for r in results],
        "要確認": len(review),
        "種類別": counts,
    }
    outputs: list[str] = []
    if out_dir:
        p = out_dir / "受付一覧.csv"
        write_csv(p, ["ファイル", "種類", "処理する業務", "備考"], [[e.rel, e.kind, "・".join(e.tasks), e.reason] for e in entries])
        outputs.append(str(p))
        p = out_dir / "要確認一覧.csv"
        write_csv(p, ["業務", "業務名", "区分", "状態", "入力元", "出力先・対象", "内容"],
                  [[x["task"], x["name"], x["level"], x["status"], x["source"], x["target"], x["message"]] for x in review])
        outputs.append(str(p))
        p = out_dir / "業務別結果.csv"
        write_csv(p, ["業務", "業務名", "状態", "履歴ID", "取り込んだファイル数", "結果の要約", "出力フォルダ"],
                  [[r["task"], r["name"], STATUS_LABELS.get(r["status"], r["status"]), r["run_id"], r["files"],
                    json.dumps({k: v for k, v in r["summary"].items() if k not in ("業務", "欠落ファイル")}, ensure_ascii=False),
                    r.get("output_dir") or ""] for r in results])
        outputs.append(str(p))
        with open(out_dir / "summary.json", "x", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        outputs.append(str(out_dir / "summary.json"))
    elapsed = round(time.perf_counter() - t0, 3)
    runner.history.finish(parent, status, summary=summary, items=notes + file_items, outputs=outputs,
                          output_dir=str(out_dir) if out_dir else None, elapsed_sec=elapsed)
    return {
        "run_id": parent, "mode": mode, "status": status, "status_label": STATUS_LABELS.get(status, status),
        "elapsed_sec": elapsed, "summary": summary, "fingerprints": fingerprints,
        "files": [e.to_dict() for e in entries], "notes": [n.to_dict() for n in notes],
        "jobs": results, "review": review, "outputs": outputs, "output_dir": str(out_dir) if out_dir else None,
    }


def load_intake(runner: Runner, run_id: int) -> dict | None:
    """履歴から受付1回分（内訳の業務を含む）を読み出す。"""
    run = runner.history.get_run(run_id)
    if not run or run["task"] != "INTAKE":
        return None
    children = runner.history.children(f"intake-{run_id}")
    jobs = [{"task": c["task"], "name": REGISTRY[c["task"]].name, "run_id": c["id"], "status": c["status"],
             "status_label": STATUS_LABELS.get(c["status"], c["status"]), "summary": c["summary"], "items": c["items"],
             "tables": [], "outputs": c["outputs"], "output_dir": c["output_dir"], "error": c["error"]} for c in children]
    review = [{"task": "受付", "name": "受付・振り分け", **{k: i[k] for k in ("level", "status", "source", "target", "message")}}
              for i in run["items"] if i["level"] in (WARN, ERROR)]
    for j in jobs:
        if j["status"] == "error":
            review.append({"task": j["task"], "name": j["name"], "level": ERROR, "status": "実行エラー",
                           "source": "", "target": "", "message": j["error"] or ""})
        review += [{"task": j["task"], "name": j["name"], **{k: i[k] for k in ("level", "status", "source", "target", "message")}}
                   for i in j["items"] if i["level"] in (WARN, ERROR)]
    files = [{"rel": i["source"], "kind": i["status"] if i["level"] != SKIP else "一時ファイル",
              "tasks": i["target"].split("・") if i["target"] else [], "reason": i["message"]}
             for i in run["items"] if i["status"] not in ("入力不足", "複数の候補")]
    return {"run_id": run["id"], "mode": run["mode"], "status": run["status"],
            "status_label": STATUS_LABELS.get(run["status"], run["status"]), "elapsed_sec": run["elapsed_sec"],
            "summary": run["summary"], "files": files, "jobs": jobs, "review": review, "outputs": run["outputs"],
            "output_dir": run["output_dir"], "error": run["error"], "params": run["params"], "started_at": run["started_at"],
            "from_history": True}
