"""タスク共通の型。各業務はこのインターフェースで実装し、ランナーが履歴記録と出力保存を担う。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 明細の重要度。UI の色分けと実行ステータスの判定に使う。
OK, WARN, ERROR, SKIP = "ok", "warn", "error", "skip"


@dataclass
class Item:
    level: str
    status: str
    source: str = ""
    target: str = ""
    message: str = ""

    def to_dict(self) -> dict:
        return {"level": self.level, "status": self.status, "source": self.source,
                "target": self.target, "message": self.message}


@dataclass
class Table:
    name: str          # 出力CSVのファイル名（拡張子なし）
    header: list[str]
    rows: list[list[Any]]


@dataclass
class Result:
    summary: dict
    items: list[Item] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    status: str | None = None          # None ならランナーが明細から判定する
    fingerprint: str | None = None     # 改名プレビューの照合値


@dataclass
class Param:
    name: str
    label: str
    kind: str = "path"        # dir / file / path / text / choice / date / number
    required: bool = True
    help: str = ""
    default: Any = None
    choices: list[str] | None = None

    def to_dict(self) -> dict:
        return {"name": self.name, "label": self.label, "kind": self.kind, "required": self.required,
                "help": self.help, "default": self.default, "choices": self.choices}


class Task:
    id: str = ""
    name: str = ""
    unit: str = ""             # 業務一覧の「1回の処理単位」
    description: str = ""
    input_formats: str = ""
    params: list[Param] = []
    changes_files: bool = False   # True なら実行前にプレビュー照合値の一致を求める

    def validate(self, params: dict) -> dict:
        out = {}
        for p in self.params:
            v = params.get(p.name)
            if v in (None, ""):
                v = p.default
            if p.required and v in (None, ""):
                raise ValueError(f"{p.label} を指定してください")
            if p.choices and v not in (None, "") and v not in p.choices:
                raise ValueError(f"{p.label} は {', '.join(p.choices)} のいずれかです")
            out[p.name] = v
        return out

    def analyze(self, params: dict) -> Result:
        raise NotImplementedError

    def preview(self, params: dict) -> Result:
        return self.analyze(params)

    def run(self, params: dict, out_dir: str) -> Result:
        return self.analyze(params)

    def describe(self) -> dict:
        return {"id": self.id, "name": self.name, "unit": self.unit, "description": self.description,
                "input_formats": self.input_formats, "changes_files": self.changes_files,
                "params": [p.to_dict() for p in self.params]}
