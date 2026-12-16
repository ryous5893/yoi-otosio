"""タスク実行の共通処理: 履歴開始 → 実行 → 出力CSV保存 → 履歴確定。"""
from __future__ import annotations

import json
import os
import time
import traceback
import uuid
from pathlib import Path

from .history import History
from .tasks import REGISTRY
from .tasks.base import ERROR, WARN, Result
from .util import unique_dir, write_csv

TASK_ORDER = ["B51", "B15", "B17", "B30", "B55", "B59", "B60", "B08", "B56"]  # 読み取りのみの処理 → 改名・移動の順

STATUS_LABELS = {
    "success": "完了",
    "review": "要確認",
    "partial": "一部失敗",
    "error": "エラー",
    "running": "実行中",
}


def default_home() -> Path:
    return Path(os.environ.get("FILEFLOW_HOME", Path.cwd() / "fileflow_data"))


class Runner:
    def __init__(self, home: str | Path | None = None):
        self.home = Path(home) if home else default_home()
        self.history = History(self.home / "history.sqlite3")
        self.output_root = self.home / "outputs"

    def execute(self, task_id: str, params: dict, mode: str = "run", *, fingerprint: str | None = None,
                batch_id: str | None = None, out_dir: Path | None = None) -> dict:
        if task_id not in REGISTRY:
            raise ValueError(f"未登録の業務IDです: {task_id}")
        if mode not in ("preview", "run"):
            raise ValueError(f"mode は preview / run です: {mode}")
        task = REGISTRY[task_id]
        run_id = self.history.start(task_id, mode, params, batch_id=batch_id)
        t0 = time.perf_counter()
        target_dir, out_dir = out_dir, None
        try:
            clean = task.validate(params)
            if mode == "preview":
                result = task.preview(clean)
            else:
                if task.changes_files:
                    if not fingerprint:
                        raise ValueError("ファイルを変更する処理です。先にプレビューし、その照合値を指定してください")
                    clean["_fingerprint"] = fingerprint
                if target_dir is not None:
                    out_dir = Path(target_dir)
                    out_dir.mkdir(parents=True)  # 既存フォルダは使わない（上書き防止）
                else:
                    out_dir = unique_dir(self.output_root, f"run{run_id:05d}_{task_id}")
                result = task.run(clean, str(out_dir))
                self._write_outputs(result, out_dir)
            status = result.status or self._judge(result)
            elapsed = round(time.perf_counter() - t0, 3)
            self.history.finish(run_id, status, summary=result.summary, items=result.items,
                                outputs=result.outputs, output_dir=str(out_dir) if out_dir else None,
                                elapsed_sec=elapsed)
            return self._response(run_id, task_id, mode, status, result, out_dir, elapsed)
        except Exception as e:  # 例外も履歴に残す
            elapsed = round(time.perf_counter() - t0, 3)
            self.history.finish(run_id, "error", error=f"{type(e).__name__}: {e}",
                                output_dir=str(out_dir) if out_dir else None, elapsed_sec=elapsed,
                                summary={"traceback": traceback.format_exc(limit=3)})
            raise RunError(run_id, e) from e

    def execute_batch(self, jobs: list[dict]) -> dict:
        """複数業務の一括処理。各業務は個別の履歴を持ち、batch_id で束ねる。"""
        batch_id = uuid.uuid4().hex[:12]
        results = []
        t0 = time.perf_counter()
        for job in jobs:
            try:
                r = self.execute(job["task"], job.get("params", {}), job.get("mode", "run"),
                                 fingerprint=job.get("fingerprint"), batch_id=batch_id)
                results.append({"task": job["task"], "run_id": r["run_id"], "status": r["status"],
                                "summary": r["summary"], "output_dir": r["output_dir"]})
            except RunError as e:
                results.append({"task": job["task"], "run_id": e.run_id, "status": "error", "error": str(e.cause)})
        return {"batch_id": batch_id, "elapsed_sec": round(time.perf_counter() - t0, 3), "results": results}

    @staticmethod
    def _judge(result: Result) -> str:
        levels = {i.level for i in result.items}
        if ERROR in levels or WARN in levels:
            return "review"
        return "success"

    @staticmethod
    def _write_outputs(result: Result, out_dir: Path) -> None:
        for t in result.tables:
            path = out_dir / f"{t.name}.csv"
            write_csv(path, t.header, t.rows)
            result.outputs.append(str(path))
        log = out_dir / "処理ログ.csv"
        write_csv(log, ["区分", "状態", "入力元", "出力先・対象", "内容"],
                  [[i.level, i.status, i.source, i.target, i.message] for i in result.items])
        result.outputs.append(str(log))
        summary = out_dir / "summary.json"
        with open(summary, "x", encoding="utf-8") as f:
            json.dump(result.summary, f, ensure_ascii=False, indent=2)
        result.outputs.append(str(summary))

    @staticmethod
    def _response(run_id, task_id, mode, status, result: Result, out_dir, elapsed) -> dict:
        return {
            "run_id": run_id, "task": task_id, "mode": mode, "status": status,
            "status_label": STATUS_LABELS.get(status, status), "elapsed_sec": elapsed,
            "summary": result.summary, "fingerprint": result.fingerprint,
            "items": [i.to_dict() for i in result.items],
            "tables": [{"name": t.name, "header": t.header, "rows": t.rows} for t in result.tables],
            "outputs": result.outputs, "output_dir": str(out_dir) if out_dir else None,
        }


class RunError(Exception):
    def __init__(self, run_id: int, cause: Exception):
        super().__init__(f"run {run_id}: {cause}")
        self.run_id = run_id
        self.cause = cause
