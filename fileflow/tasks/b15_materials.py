"""B15 入稿素材の不足チェック: 案件ごとの必須素材と提出済み素材を突合する。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..util import col, nfkc, parse_int, read_csv
from .base import ERROR, OK, SKIP, WARN, Item, Param, Result, Table, Task

DEFAULT_RULES = {
    # 媒体ごとの必須素材（案件一覧に「必須素材」列があればそちらを優先）
    "media": {
        "チラシ": ["ロゴ", "メイン画像", "原稿", "地図"],
        "ポスター": ["ロゴ", "メイン画像", "原稿"],
        "Webバナー": ["ロゴ", "メイン画像", "原稿"],
        "カタログ": ["ロゴ", "商品画像", "原稿"],
    },
    # ファイル名に含まれる語から素材種別を判定する
    "keywords": {
        "ロゴ": ["ロゴ", "logo"],
        "メイン画像": ["メイン画像", "メイン", "main", "kv", "キービジュアル"],
        "商品画像": ["商品画像", "商品", "product", "item"],
        "原稿": ["原稿", "テキスト", "copy", "text", "manuscript"],
        "地図": ["地図", "map", "アクセス"],
    },
}
SPLIT = re.compile(r"[;；、,，/／|]")


def load_rules(path: str | None) -> dict:
    if not path:
        return DEFAULT_RULES
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def classify(filename: str, keywords: dict) -> list[str]:
    stem = nfkc(os.path.splitext(filename)[0]).lower()
    hits = []
    for kind, words in keywords.items():
        for w in sorted(words, key=len, reverse=True):
            w = nfkc(w).lower()
            if w.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", stem):
                    hits.append(kind)
                    break
            elif w in stem:
                hits.append(kind)
                break
    return hits


def load_submitted(path: str) -> list[dict]:
    """提出物を [{案件ID, ファイル名, サイズ, 行}] で返す。CSV一覧または案件IDごとのフォルダに対応。"""
    p = Path(path)
    out = []
    if p.is_dir():
        for sub in sorted(p.iterdir()):
            if not sub.is_dir():
                continue
            for f in sorted(sub.iterdir()):
                if f.is_file():
                    out.append({"案件ID": nfkc(sub.name), "ファイル名": f.name, "サイズ": f.stat().st_size,
                                "行": str(f)})
        return out
    for r in read_csv(p):
        size = parse_int(col(r, "サイズ", "サイズ(byte)", "size"))
        out.append({"案件ID": nfkc(col(r, "案件ID", "案件番号", "project_id")), "ファイル名": col(r, "ファイル名", "file"),
                    "サイズ": size, "行": f"{p.name}:{r.line_no}"})
    return out


class MaterialCheckTask(Task):
    id = "B15"
    name = "入稿素材の不足チェック"
    unit = "案件50行"
    description = "案件一覧の必須素材と、提出済みファイルの素材種別を突合して不足を判定する。"
    input_formats = ("案件一覧CSV（案件ID, 案件名, 媒体, 必須素材[任意・;区切り]）／"
                     "提出物: CSV一覧（案件ID, ファイル名, サイズ）または 案件IDごとのフォルダ")
    params = [
        Param("projects", "案件一覧CSV", "file"),
        Param("submitted", "提出物（CSV一覧またはフォルダ）", "path"),
        Param("rules", "素材ルールJSON", "file", required=False, help="媒体別の必須素材とファイル名の判定語。省略時は既定値"),
    ]

    def analyze(self, params: dict) -> Result:
        rules = load_rules(params.get("rules"))
        media_map = {nfkc(k): v for k, v in rules["media"].items()}
        projects = read_csv(params["projects"])
        submitted = load_submitted(params["submitted"])

        by_project: dict[str, list[dict]] = {}
        for s in submitted:
            kinds = classify(s["ファイル名"], rules["keywords"])
            s["種別"] = kinds
            by_project.setdefault(s["案件ID"], []).append(s)

        items, result_rows, file_rows = [], [], []
        known_ids = set()
        counts = {"充足": 0, "不足": 0, "未提出": 0, "判定不可": 0}
        for r in projects:
            pid = nfkc(col(r, "案件ID", "案件番号", "project_id"))
            pname = col(r, "案件名", "name")
            media = nfkc(col(r, "媒体", "種別", "media"))
            if not pid:
                items.append(Item(ERROR, "判定不可", f"案件一覧:{r.line_no}", "", "案件IDが空です"))
                counts["判定不可"] += 1
                continue
            if pid in known_ids:
                items.append(Item(WARN, "案件ID重複", pid, pname, f"案件一覧 {r.line_no} 行目は重複のため照合対象外"))
                continue
            known_ids.add(pid)
            explicit = [nfkc(x) for x in SPLIT.split(col(r, "必須素材", "required")) if nfkc(x)]
            required = explicit or media_map.get(media, [])
            files = by_project.get(pid, [])
            have: dict[str, list[str]] = {}
            notes = []
            for s in files:
                if s["サイズ"] == 0:
                    file_rows.append([pid, s["ファイル名"], "・".join(s["種別"]), "空ファイル（提出扱いにしない）"])
                    notes.append(f"空ファイル: {s['ファイル名']}")
                    continue
                if len(s["種別"]) == 1:
                    have.setdefault(s["種別"][0], []).append(s["ファイル名"])
                    state = "照合済" if s["種別"][0] in required else "必須外の素材"
                elif not s["種別"]:
                    state = "種別不明"
                    notes.append(f"種別不明: {s['ファイル名']}")
                else:
                    state = "種別が複数該当（" + "・".join(s["種別"]) + "）"
                    notes.append(f"種別が複数: {s['ファイル名']}")
                file_rows.append([pid, s["ファイル名"], "・".join(s["種別"]), state])
            if not required:
                verdict, level = "判定不可", ERROR
                notes.insert(0, f"媒体「{media or '未記入'}」の必須素材が定義されていません")
            else:
                lacking = [k for k in required if k not in have]
                if not files:
                    verdict, level = "未提出", WARN
                elif lacking:
                    verdict, level = "不足", WARN
                else:
                    verdict, level = "充足", OK
            counts[verdict] += 1
            lacking = [k for k in required if k not in have] if required else []
            submitted_kinds = [k for k in required if k in have] + [k for k in have if k not in required]
            result_rows.append([pid, pname, media, "・".join(required), "・".join(submitted_kinds),
                                "・".join(lacking), verdict, len(files), "／".join(notes)])
            msg = ("不足: " + "・".join(lacking)) if lacking else ""
            items.append(Item(level, verdict, pid, pname, "／".join(x for x in [msg] + notes if x)))

        for pid in sorted(set(by_project) - known_ids):
            names = ", ".join(s["ファイル名"] for s in by_project[pid])
            items.append(Item(WARN, "案件一覧にない提出", pid, "", names))
            for s in by_project[pid]:
                file_rows.append([pid, s["ファイル名"], "・".join(s["種別"]), "案件一覧にない案件"])

        summary = {"業務": f"{self.id} {self.name}", "案件数": len(known_ids), "提出ファイル数": len(submitted),
                   **counts, "案件一覧にない提出": len(set(by_project) - known_ids)}
        return Result(summary=summary, items=items, tables=[
            Table("不足チェック結果", ["案件ID", "案件名", "媒体", "必須素材", "提出済み素材", "不足素材", "判定", "提出ファイル数", "備考"], result_rows),
            Table("提出ファイル照合", ["案件ID", "ファイル名", "判定した素材種別", "状態"], file_rows),
        ])


TASK = MaterialCheckTask()
