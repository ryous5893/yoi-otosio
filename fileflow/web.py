"""ブラウザ画面用のローカルHTTPサーバ（127.0.0.1 のみで待ち受ける）。"""
from __future__ import annotations

import json
import mimetypes
import os
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .intake import classify, load_intake, run_intake
from .runner import STATUS_LABELS, RunError, Runner
from .tasks import REGISTRY

STATIC = Path(__file__).resolve().parent / "static"
SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
PATH_KINDS = {"dir", "file", "path"}


def resolve_path(value, base: str | None):
    """相対パスを基準フォルダからの場所として補う（完全なパスはそのまま）。リストにも対応。"""
    if isinstance(value, (list, tuple)):
        return [resolve_path(v, base) for v in value]
    if not isinstance(value, str) or not value.strip() or not base:
        return value
    v = value.strip().strip('"')
    return v if os.path.isabs(v) else os.path.normpath(os.path.join(base, v))


def guard_samples(paths) -> None:
    """同梱サンプル（正解データ）の中でファイルを動かす実行を止める。プレビューと読み取りのみの業務は可。"""
    items = paths if isinstance(paths, (list, tuple)) else [paths]
    root = os.path.normcase(str(SAMPLES_DIR))
    for p in items:
        if isinstance(p, str) and p and os.path.normcase(os.path.abspath(p)).startswith(root):
            raise ValueError("samples フォルダは正解データのため、ファイルを改名・移動する実行はできません（プレビューは可）。"
                             "計測キット（python -m fileflow kit）か、samples をコピーしたフォルダで実行してください")
ALLOWED_HOSTS = ("127.0.0.1", "localhost")


def make_handler(runner: Runner):
    class Handler(BaseHTTPRequestHandler):
        server_version = "fileflow"

        def log_message(self, fmt, *args):  # 標準エラーへのアクセスログを抑える
            pass

        # ---- 共通 ----
        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            origin = self.headers.get("Origin")
            if host not in ALLOWED_HOSTS:
                return False
            if origin and urlparse(origin).hostname not in ALLOWED_HOSTS:
                return False
            return True

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=200):
            self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _body(self) -> dict:
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                raise ValueError("Content-Type は application/json にしてください")
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) or b"{}"
            try:
                return json.loads(raw.decode("utf-8"))
            except UnicodeDecodeError:  # Windows のコマンドラインツールから CP932 で送られた場合
                return json.loads(raw.decode("cp932"))

        # ---- GET ----
        def do_GET(self):
            if not self._host_ok():
                return self._json({"error": "forbidden"}, 403)
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                if url.path in ("/", "/index.html"):
                    return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                if url.path == "/api/tasks":
                    return self._json({"tasks": [t.describe() for t in REGISTRY.values()], "status_labels": STATUS_LABELS,
                                       "home": str(runner.home), "samples_dir": str(SAMPLES_DIR)})
                if url.path == "/api/history":
                    top = q.get("all", ["0"])[0] != "1"
                    return self._json({"runs": runner.history.list_runs(int(q.get("limit", ["100"])[0]), top_only=top)})
                if url.path.startswith("/api/intake/"):
                    r = load_intake(runner, int(url.path.rsplit("/", 1)[1]))
                    return self._json(r) if r else self._json({"error": "not found"}, 404)
                if url.path.startswith("/api/history/"):
                    run = runner.history.get_run(int(url.path.rsplit("/", 1)[1]))
                    return self._json(run) if run else self._json({"error": "not found"}, 404)
                if url.path == "/api/output":
                    return self._output(int(q["run"][0]), q["path"][0])
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            self._json({"error": "not found"}, 404)

        def _output(self, run_id: int, path: str):
            """実行の出力ファイルだけをダウンロードさせる（任意パスの読み出しは不可）。"""
            run = runner.history.get_run(run_id)
            if not run or path not in run["outputs"] or not os.path.isfile(path):
                return self._json({"error": "not found"}, 404)
            name = os.path.basename(path)
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            self._send(200, Path(path).read_bytes(), ctype,
                       {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

        # ---- POST ----
        def do_POST(self):
            if not self._host_ok():
                return self._json({"error": "forbidden"}, 403)
            url = urlparse(self.path)
            try:
                body = self._body()
                if url.path == "/api/execute":
                    task = REGISTRY.get(body.get("task"))
                    params = dict(body.get("params") or {})
                    if task:
                        kinds = {p.name: p.kind for p in task.params}
                        params = {k: resolve_path(v, body.get("base")) if kinds.get(k) in PATH_KINDS else v
                                  for k, v in params.items()}
                        if task.changes_files and body.get("mode") == "run":
                            guard_samples([params.get("source"), params.get("dest")])
                    r = runner.execute(body["task"], params, body.get("mode", "preview"),
                                       fingerprint=body.get("fingerprint"))
                    return self._json(r)
                if url.path == "/api/batch":
                    return self._json(runner.execute_batch(body["jobs"]))
                if url.path == "/api/intake":
                    paths = resolve_path(body.get("paths") or [], body.get("base"))
                    if body.get("mode") == "run":
                        guard_samples(paths)
                    return self._json(run_intake(runner, paths,
                                                 body.get("mode", "preview"),
                                                 body.get("settings") or {}, body.get("confirm")))
                if url.path == "/api/classify":
                    return self._json({"files": [e.to_dict() for e in classify(body.get("paths") or [])]})
                if url.path == "/api/open":
                    return self._open(body["run_id"])
            except RunError as e:
                return self._json({"error": str(e.cause), "run_id": e.run_id}, 400)
            except (ValueError, KeyError, json.JSONDecodeError) as e:
                return self._json({"error": str(e)}, 400)
            self._json({"error": "not found"}, 404)

        def _open(self, run_id: int):
            run = runner.history.get_run(int(run_id))
            if not run or not run.get("output_dir") or not os.path.isdir(run["output_dir"]):
                return self._json({"error": "出力フォルダがありません"}, 404)
            if hasattr(os, "startfile"):
                os.startfile(run["output_dir"])  # Windows のエクスプローラーで開く
                return self._json({"opened": run["output_dir"]})
            return self._json({"path": run["output_dir"]})

    return Handler


def _already_running(port: int) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/tasks", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False  # Windows で同じポートに2つ目が起動しないようにする


def serve(runner: Runner, port: int = 8765, open_browser: bool = True) -> None:
    if _already_running(port):  # 既に起動している → 画面を開くだけ
        url = f"http://127.0.0.1:{port}/"
        print(f"fileflow は既に起動しています: {url}")
        if open_browser:
            webbrowser.open(url)
        return
    httpd = _Server(("127.0.0.1", port), make_handler(runner))
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"fileflow 画面: {url}  （履歴と出力: {runner.home}）  Ctrl+C で終了")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
