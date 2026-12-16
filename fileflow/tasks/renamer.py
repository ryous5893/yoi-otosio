"""B08 書類ファイル名の整理 / B56 配送伝票のリネームと仕分け。

流れ: プレビュー（旧パス→新パス、衝突・対象外を表示）→ 照合値を確認して実行 → 結果と失敗理由を記録。
- 既存ファイルは上書きしない（fsops.safe_move）。
- 実行時にプレビュー後の変化を検出したら何もせず中止する。
- 途中で失敗しても残りは続行し、再実行すると未処理分だけが対象になる。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import fsops
from ..fsops import DestinationExists
from ..util import nfkc, safe_component
from .base import ERROR, OK, SKIP, WARN, Item, Param, Result, Table, Task

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"

IGNORED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
SEPARATORS = re.compile(r"[\s_\-・.,()\[\]{}「」【】『』~〜]+")
COPY_MARKERS = [
    re.compile(r"\s*-\s*コピー(\s*\(\d+\))?$"),
    re.compile(r"\s*-\s*copy(\s*\(\d+\))?$", re.I),
    re.compile(r"\s*\(\d{1,2}\)$"),
    re.compile(r"^コピー\s*[~〜]\s*"),
]
DATE_PATTERNS = [
    (re.compile(r"令和(\d{1,2})年(\d{1,2})月(\d{1,2})日"), True),
    (re.compile(r"(?<![A-Za-z0-9])R(\d{1,2})[.\-](\d{1,2})[.\-](\d{1,2})(?!\d)"), True),
    (re.compile(r"(20\d{2})年(\d{1,2})月(\d{1,2})日"), False),
    (re.compile(r"(?<!\d)(20\d{2})[-./](\d{1,2})[-./](\d{1,2})(?!\d)"), False),
    (re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)"), False),
]
EXT_ALIASES = {".jpeg": ".jpg", ".tif": ".tiff"}

MOVE, UNCHANGED, EXCLUDED, CONFLICT, DONE, FAILED = "move", "unchanged", "excluded", "conflict", "done", "failed"
STATUS_JA = {MOVE: "改名予定", UNCHANGED: "変更なし", EXCLUDED: "対象外", CONFLICT: "衝突",
             DONE: "完了", FAILED: "失敗"}


def load_rules(task_id: str, override: str | None = None) -> dict:
    path = Path(override) if override else RULES_DIR / f"{task_id}.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _key(path: str) -> str:
    """衝突判定用キー。Windows と同様に大文字小文字を区別しない。"""
    return os.path.normcase(os.path.abspath(path)).casefold()


@dataclass
class Entry:
    src: str
    name: str
    size: int
    mtime_ns: int
    dst: str | None = None
    status: str = MOVE
    reason: str = ""
    notes: list[str] = field(default_factory=list)


class _Parser:
    def __init__(self, rules: dict):
        self.rules = rules
        self.fields = rules["fields"]
        self.exts = {e.lower() for e in rules.get("extensions", [])}

    def parse(self, filename: str) -> tuple[dict | None, str, list[str]]:
        """(フィールド値, 失敗理由, 備考) を返す。"""
        notes: list[str] = []
        stem, ext = os.path.splitext(filename)
        ext = EXT_ALIASES.get(ext.lower(), ext.lower())
        if self.exts and ext not in self.exts and ext.replace(".tiff", ".tif") not in self.exts:
            return None, f"対象外の拡張子です（{ext or '拡張子なし'}）", notes
        s = nfkc(stem)
        for pat in COPY_MARKERS:
            s2 = pat.sub("", s)
            if s2 != s:
                notes.append("コピー表記を除去")
                s = s2.strip()
        used = [False] * len(s)
        values: dict = {"ext": ext}
        for f in self.fields:
            kind = f["type"]
            if kind == "date":
                v, err = self._date(s, used)
                if v:
                    v = v.strftime(f.get("format", "%Y%m%d"))
            elif kind == "alias":
                v, err = self._alias(s, used, f)
            elif kind == "digits":
                v, err = self._digits(s, used, f)
            elif kind == "rest":
                v, err = self._rest(s, used, f), None
            else:
                raise ValueError(f"未対応のフィールド種別: {kind}")
            if err:
                return None, err, notes
            if not v:
                return None, f.get("missing", f"{f['name']} を読み取れません"), notes
            values[f["name"]] = v
        return values, "", notes

    @staticmethod
    def _free(used: list[bool], a: int, b: int) -> bool:
        return not any(used[a:b])

    @staticmethod
    def _mark(used: list[bool], a: int, b: int) -> None:
        for i in range(a, b):
            used[i] = True

    def _date(self, s: str, used: list[bool]):
        found: set[dt.date] = set()
        for pat, reiwa in DATE_PATTERNS:
            masked = "".join(" " if used[i] else c for i, c in enumerate(s))
            for m in pat.finditer(masked):
                if not self._free(used, m.start(), m.end()):
                    continue
                y, mo, d = (int(x) for x in m.groups())
                if reiwa:
                    y += 2018
                try:
                    found.add(dt.date(y, mo, d))
                except ValueError:
                    continue
                self._mark(used, m.start(), m.end())
        if len(found) > 1:
            return None, "日付が複数含まれています（" + "・".join(sorted(x.isoformat() for x in found)) + "）"
        return (next(iter(found)) if found else None), None

    def _alias(self, s: str, used: list[bool], f: dict):
        low = s.lower()
        pairs = sorted(((nfkc(a).lower(), canon) for canon, aliases in f["map"].items() for a in aliases),
                       key=lambda p: -len(p[0]))
        found: set[str] = set()
        for alias, canon in pairs:
            start = 0
            while True:
                i = low.find(alias, start)
                if i < 0:
                    break
                j = i + len(alias)
                start = i + 1
                if not self._free(used, i, j):
                    continue
                if alias.isascii():
                    before = low[i - 1] if i > 0 else ""
                    after = low[j] if j < len(low) else ""
                    if (before and before.isascii() and before.isalnum()) or (after and after.isascii() and after.isalnum()):
                        continue
                found.add(canon)
                self._mark(used, i, j)
        if len(found) > 1:
            return None, f"{f.get('label', f['name'])}の候補が複数あります（{'・'.join(sorted(found))}）"
        return (next(iter(found)) if found else None), None

    def _digits(self, s: str, used: list[bool], f: dict):
        lo, hi = f.get("min", 1), f.get("max", 99)
        found: set[str] = set()
        masked = "".join(" " if used[i] else c for i, c in enumerate(s))  # 読み取り済み（日付など）を伏せる
        for m in re.finditer(r"(?<!\d)\d[\d\-]*\d(?!\d)", masked):
            if not self._free(used, m.start(), m.end()):
                continue
            digits = m.group().replace("-", "")
            if lo <= len(digits) <= hi:
                found.add(digits)
                self._mark(used, m.start(), m.end())
        if len(found) > 1:
            return None, "番号の候補が複数あります（" + "・".join(sorted(found)) + "）"
        return (next(iter(found)) if found else None), None

    @staticmethod
    def _rest(s: str, used: list[bool], f: dict) -> str:
        rest = "".join(" " if used[i] else c for i, c in enumerate(s))
        pats = [re.compile(p) for p in f.get("remove_patterns", [])]
        for p in pats:
            rest = p.sub(" ", rest.strip())
        tokens = []
        for t in SEPARATORS.split(rest):
            for p in pats:
                t = p.sub("", t)
            if t:
                tokens.append(t)
        return "".join(tokens)


class RenameTask(Task):
    changes_files = True

    def __init__(self, task_id: str, name: str, unit: str, description: str, default_dest_help: str):
        self.id, self.name, self.unit, self.description = task_id, name, unit, description
        rules = load_rules(task_id)
        self.input_formats = f"フォルダ直下のファイル（{', '.join(rules.get('extensions', []))}）。命名規則: {rules['template']}"
        self.params = [
            Param("source", "対象フォルダ", "dir", help="改名するファイルが入ったフォルダ（直下のみ）"),
            Param("dest", "出力先フォルダ", "dir", required=False, help=default_dest_help),
            Param("on_conflict", "同名の扱い", "choice", required=False, default="skip", choices=["skip", "suffix"],
                  help="skip: 衝突したファイルは動かさない / suffix: 末尾に _2, _3 を付けて改名"),
            Param("rules", "規則ファイル", "file", required=False, help="省略時は同梱の規則（fileflow/rules）"),
        ]

    # ---- 計画作成 ----
    def plan(self, params: dict) -> tuple[list[Entry], list[Entry], dict]:
        src_param = params["source"]
        if isinstance(src_param, (list, tuple)):  # 受付で振り分けられたファイルの一覧
            paths = sorted((os.path.abspath(p) for p in src_param), key=str.casefold)
            for p in paths:
                if not os.path.isfile(p):
                    raise ValueError(f"ファイルが見つかりません: {p}")
            source = os.path.commonpath([os.path.dirname(p) for p in paths]) if paths else os.getcwd()
        else:
            source = os.path.abspath(src_param)
            if not os.path.isdir(source):
                raise ValueError(f"対象フォルダが見つかりません: {source}")
            paths = [os.path.join(source, n) for n in sorted(os.listdir(source), key=str.casefold)]
            paths = [p for p in paths if os.path.isfile(p)]
        fixed_dest = os.path.abspath(params["dest"]) if params.get("dest") else None
        dest = fixed_dest or source
        rules = load_rules(self.id, params.get("rules"))
        parser = _Parser(rules)
        entries: list[Entry] = []
        for path in paths:
            name = os.path.basename(path)
            st = os.stat(path)
            e = Entry(src=path, name=name, size=st.st_size, mtime_ns=st.st_mtime_ns)
            entries.append(e)
            if name.lower() in IGNORED_NAMES or name.startswith(("~$", ".")):
                e.status, e.reason = EXCLUDED, "一時ファイル・システムファイル"
                continue
            values, err, notes = parser.parse(name)
            e.notes = notes
            if values is None:
                e.status, e.reason = EXCLUDED, err
                continue
            rendered = rules["template"].format(**{k: (v if k == "ext" else safe_component(v)) for k, v in values.items()})
            parts = rendered.split("/")
            base = fixed_dest or os.path.dirname(path)
            if not fixed_dest and len(parts) > 1 and os.path.basename(base) == parts[-2]:
                base = os.path.dirname(base)  # 既に正しい仕分け先フォルダにある → その親を基準にする
            e.dst = os.path.normpath(os.path.join(base, *parts))
            if e.dst == e.src:
                e.status = UNCHANGED
        self._resolve(entries, params.get("on_conflict") or "skip")
        ordered = self._order(entries)
        info = {"source": source, "dest": dest, "rules": rules}
        return entries, ordered, info

    def _resolve(self, entries: list[Entry], on_conflict: str) -> None:
        # 1) 計画内で同じ移動先になるもの
        groups: dict[str, list[Entry]] = {}
        for e in entries:
            if e.status in (MOVE, UNCHANGED):
                groups.setdefault(_key(e.dst), []).append(e)
        claimed = {k for k in groups}
        for g in groups.values():
            if len(g) < 2:
                continue
            keeper = next((e for e in g if e.status == UNCHANGED), None)
            if keeper is None and on_conflict == "suffix":
                keeper = g[0]
            for e in g:
                if e is keeper:
                    continue
                if on_conflict == "suffix":
                    self._suffix(e, claimed)
                else:
                    e.status = CONFLICT
                    if keeper and self._same_content(e.src, keeper.src):
                        e.reason = f"同一内容のファイルが既にあります（二重登録の可能性）: {os.path.basename(keeper.src)}"
                    elif keeper:
                        e.reason = "改名後の名前が既存ファイルと同じになります: " + os.path.basename(keeper.src)
                    else:
                        e.reason = "複数のファイルが同じ名前になります: " + ", ".join(x.name for x in g)
        # 2) ディスク上に既にある移動先（先に動くファイルが空ける場合は除く）
        changed = True
        while changed:
            changed = False
            moving = {_key(e.src): e for e in entries if e.status == MOVE}
            for e in entries:
                if e.status != MOVE or not os.path.lexists(e.dst):
                    continue
                if _key(e.dst) == _key(e.src):
                    continue  # 大文字小文字だけの変更
                if _key(e.dst) in moving:
                    continue  # 移動先を使っているファイルも移動予定
                if on_conflict == "suffix":
                    self._suffix(e, claimed)
                else:
                    e.status = CONFLICT
                    e.reason = "移動先に同名ファイルがあります（上書きしません）"
                    if self._same_content(e.src, e.dst):
                        e.reason = "移動先に同一内容のファイルがあります（二重登録の可能性。上書きしません）"
                changed = True

    @staticmethod
    def _suffix(e: Entry, claimed: set[str]) -> None:
        base, ext = os.path.splitext(e.dst)
        n = 2
        while True:
            cand = f"{base}_{n}{ext}"
            if _key(cand) not in claimed and not os.path.lexists(cand):
                break
            n += 1
        claimed.add(_key(cand))
        e.dst = cand
        e.status = MOVE
        e.notes.append(f"同名のため _{n} を付与")

    @staticmethod
    def _same_content(a: str, b: str) -> bool:
        try:
            if os.path.getsize(a) != os.path.getsize(b):
                return False
            return _sha256(a) == _sha256(b)
        except OSError:
            return False

    @staticmethod
    def _order(entries: list[Entry]) -> list[Entry]:
        """移動先を空けるファイルを先に動かす順序。循環は衝突として扱う。"""
        moves = [e for e in entries if e.status == MOVE]
        by_src = {_key(e.src): e for e in moves}
        ordered: list[Entry] = []
        state: dict[int, int] = {}

        def visit(e: Entry, stack: list[Entry]) -> bool:
            s = state.get(id(e))
            if s == 2:
                return True
            if s == 1:
                for x in stack[stack.index(e):]:
                    x.status, x.reason = CONFLICT, "改名先が互いに入れ替わる循環になっています"
                return False
            state[id(e)] = 1
            dep = by_src.get(_key(e.dst)) if _key(e.dst) != _key(e.src) else None
            ok = True
            if dep is not None:
                ok = visit(dep, stack + [e])
                if not ok or dep.status != MOVE:
                    if e.status == MOVE:
                        e.status, e.reason = CONFLICT, "移動先のファイルが移動できないため保留"
                    ok = False
            state[id(e)] = 2
            if ok and e.status == MOVE:
                ordered.append(e)
            return ok

        for e in moves:
            visit(e, [])
        return [e for e in ordered if e.status == MOVE]

    @staticmethod
    def fingerprint(entries: list[Entry], info: dict) -> str:
        payload = [(e.src, e.size, e.mtime_ns, e.dst, e.status) for e in entries]
        raw = json.dumps([info["source"], info["dest"], info["rules"], payload], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    # ---- 表示・記録 ----
    def _result(self, entries: list[Entry], info: dict, fp: str, applied: bool, extra: dict | None = None) -> Result:
        def rel(p: str | None, root: str) -> str:
            if not p:
                return ""
            try:
                return os.path.relpath(p, root)
            except ValueError:
                return p

        src_root, dst_root = info["source"], info["dest"]
        items, rows = [], []
        levels = {MOVE: OK, DONE: OK, UNCHANGED: SKIP, EXCLUDED: WARN, CONFLICT: WARN, FAILED: ERROR}
        for e in entries:
            note = "／".join(e.notes)
            msg = "／".join(x for x in (e.reason, note) if x)
            items.append(Item(levels[e.status], STATUS_JA[e.status], rel(e.src, src_root), rel(e.dst, dst_root), msg))
            rows.append([e.name, rel(e.dst, dst_root), STATUS_JA[e.status], e.reason, note, e.src, e.dst or ""])
        counts = {STATUS_JA[k]: sum(1 for e in entries if e.status == k) for k in STATUS_JA}
        summary = {"業務": f"{self.id} {self.name}", "対象フォルダ": src_root, "出力先フォルダ": dst_root,
                   "命名規則": info["rules"]["template"], "ファイル数": len(entries),
                   **{k: v for k, v in counts.items() if v or k in ("改名予定", "対象外", "衝突")},
                   "照合値": fp}
        if extra:
            summary.update(extra)
        table = Table("改名結果" if applied else "改名プレビュー",
                      ["元のファイル名", "新しい名前（出力先からの相対パス）", "結果", "理由", "備考", "元のパス", "新しいパス"], rows)
        return Result(summary=summary, items=items, tables=[table], fingerprint=fp)

    def preview(self, params: dict) -> Result:
        entries, _, info = self.plan(params)
        return self._result(entries, info, self.fingerprint(entries, info), applied=False)

    analyze = preview

    def run(self, params: dict, out_dir: str) -> Result:
        entries, ordered, info = self.plan(params)
        fp = self.fingerprint(entries, info)
        if params.get("_fingerprint") != fp:
            raise ValueError("プレビュー後に対象ファイルまたは規則が変わりました。もう一度プレビューして確認してください"
                             f"（指定: {params.get('_fingerprint')} / 現在: {fp}）")
        for e in ordered:
            try:
                os.makedirs(os.path.dirname(e.dst), exist_ok=True)
                fsops.safe_move(e.src, e.dst)
                e.status = DONE
            except DestinationExists:
                e.status, e.reason = FAILED, "移動先に同名ファイルが現れたため中止（上書きしていません）"
            except Exception as ex:  # 権限・ロック・ディスク不足など
                e.status, e.reason = FAILED, f"{type(ex).__name__}: {ex}"
        verify = self._verify(entries)
        result = self._result(entries, info, fp, applied=True, extra=verify)
        result.status = "partial" if any(e.status == FAILED for e in entries) or verify["欠落"] else \
            ("review" if any(e.status in (EXCLUDED, CONFLICT) for e in entries) else "success")
        return result

    @staticmethod
    def _verify(entries: list[Entry]) -> dict:
        """実行後の確認: すべてのファイルが元の場所か移動先のどちらかに、同じサイズで存在すること。"""
        missing, size_mismatch = [], []
        for e in entries:
            where = e.dst if e.status == DONE else e.src
            if not os.path.isfile(where):
                missing.append(e.name)
            elif os.path.getsize(where) != e.size:
                size_mismatch.append(e.name)
            if e.status == DONE and os.path.exists(e.src) and _key(e.src) != _key(e.dst):
                missing.append(f"{e.name}（元ファイルが残存）")
        return {"確認_実行前ファイル数": len(entries),
                "確認_実行後ファイル数": len(entries) - len(missing),
                "欠落": len(missing), "サイズ不一致": len(size_mismatch),
                "欠落ファイル": missing + size_mismatch}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


B08 = RenameTask("B08", "書類ファイル名の整理", "書類30件",
                 "書類ファイル名を「日付_書類種別_取引先」に統一する。",
                 "省略時は対象フォルダ内でそのまま改名")
B56 = RenameTask("B56", "配送伝票のリネームと仕分け", "伝票ファイル20個",
                 "配送伝票を「配送業者フォルダ/出荷日_配送業者_送り状番号」に改名・仕分けする。",
                 "省略時は対象フォルダの中に配送業者別フォルダを作る")
