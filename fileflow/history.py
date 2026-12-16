"""実行履歴 (SQLite)。プレビュー・実行・一括処理のすべてを1つの履歴で確認できる。"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT,
    task TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    elapsed_sec REAL,
    params TEXT,
    summary TEXT,
    outputs TEXT,
    output_dir TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS run_items (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL,
    level TEXT NOT NULL,
    status TEXT NOT NULL,
    source TEXT,
    target TEXT,
    message TEXT,
    PRIMARY KEY (run_id, seq)
);
"""


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class History:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def start(self, task: str, mode: str, params: dict, batch_id: str | None = None) -> int:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO runs(batch_id, task, mode, status, started_at, params) VALUES (?,?,?,?,?,?)",
                (batch_id, task, mode, "running", _now(), json.dumps(params, ensure_ascii=False)),
            )
            return int(cur.lastrowid)

    def finish(self, run_id: int, status: str, *, summary: dict | None = None, items: Iterable[Any] = (),
               outputs: list[str] | None = None, output_dir: str | None = None, error: str | None = None,
               elapsed_sec: float | None = None) -> None:
        with self._conn() as c:
            c.executemany(
                "INSERT INTO run_items(run_id, seq, level, status, source, target, message) VALUES (?,?,?,?,?,?,?)",
                [(run_id, i, it.level, it.status, it.source, it.target, it.message) for i, it in enumerate(items, 1)],
            )
            c.execute(
                "UPDATE runs SET status=?, finished_at=?, elapsed_sec=?, summary=?, outputs=?, output_dir=?, error=? WHERE id=?",
                (status, _now(), elapsed_sec, json.dumps(summary or {}, ensure_ascii=False),
                 json.dumps(outputs or [], ensure_ascii=False), output_dir, error, run_id),
            )

    def list_runs(self, limit: int = 100, top_only: bool = False) -> list[dict]:
        """top_only=True なら受付の内訳（子の実行）を除いた一覧。"""
        where = "WHERE batch_id IS NULL OR batch_id NOT LIKE 'intake-%'" if top_only else ""
        with self._conn() as c:
            rows = c.execute(f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [self._run_dict(r) for r in rows]

    def children(self, batch_id: str) -> list[dict]:
        with self._conn() as c:
            ids = [r[0] for r in c.execute("SELECT id FROM runs WHERE batch_id=? ORDER BY id", (batch_id,))]
        return [self.get_run(i) for i in ids]

    def get_run(self, run_id: int) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if r is None:
                return None
            items = c.execute("SELECT * FROM run_items WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        d = self._run_dict(r)
        d["items"] = [dict(i) for i in items]
        return d

    @staticmethod
    def _run_dict(r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in ("params", "summary", "outputs"):
            d[k] = json.loads(d[k]) if d.get(k) else ({} if k != "outputs" else [])
        return d
