"""画面の表示と結果の保存。このPCからのみ接続できる。"""
import base64
import json
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import core

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "出力"
PORT = 8765
MAX_BYTES = 80 * 1024 * 1024


def save(result, out=OUT):
    """実行ごとに新しいフォルダへ保存し、過去の結果を上書きしない。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder, n = out / stamp, 2
    while folder.exists():
        folder, n = out / f"{stamp}_{n}", n + 1
    folder.mkdir(parents=True)
    log, issues = [], []
    for r in result["results"]:
        for o in r["outputs"]:
            (folder / r["id"]).mkdir(exist_ok=True)
            (folder / r["id"] / o["file"]).write_bytes(core.to_csv(o["columns"], o["rows"]))
        levels = [i[0] for i in r["issues"]]
        log.append([r["id"], r["name"], r["date"] or "", r["status"], " / ".join(r["inputs"]),
                    " / ".join(f"{k}={v}" for k, v in r["summary"]),
                    levels.count(core.ERROR), levels.count(core.WARN)])
        issues += [[r["id"], *i] for i in r["issues"]]
    (folder / "処理記録.csv").write_bytes(core.to_csv(
        ["業務ID", "業務名", "基準日", "結果", "入力ファイル", "件数・集計", "エラー件数", "注意件数"], log))
    (folder / "チェック結果.csv").write_bytes(core.to_csv(["業務ID", "種別", "ファイル", "行", "内容"], issues))
    return folder


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # Windowsで二重に起動できてしまうのを防ぐ
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.local():
            return self.reply(403, {"error": "接続元が不正です"})
        if self.path == "/":
            return self.reply(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/settings":
            return self.reply(200, {"dates": core.SETTINGS["基準日"], "names": core.NAMES})
        self.reply(404, {"error": "見つかりません"})

    def do_POST(self):
        self.close_connection = True
        # 独自ヘッダーを必須にして、他のWebサイトからの送信を防ぐ
        if not self.local() or self.headers.get("X-App") != "progress":
            return self.reply(403, {"error": "接続元が不正です"})
        if self.path != "/api/run":
            return self.reply(404, {"error": "見つかりません"})
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BYTES:
            return self.reply(413, {"error": "ファイルが大きすぎます"})
        try:
            req = json.loads(self.rfile.read(size))
            files = [(f["name"], base64.b64decode(f["data"])) for f in req["files"]]
            result = core.run(files, req.get("dates"))
        except (ValueError, KeyError, TypeError) as e:
            return self.reply(400, {"error": f"入力を読み取れません: {e}"})
        if result["results"]:
            try:
                result["folder"] = str(save(result))
            except OSError as e:
                return self.reply(500, {"error": f"結果を保存できません: {e}"})
        self.reply(200, result)

    def log_message(self, *_):
        pass


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"ポート {PORT} は使用中です。すでに起動していれば {url} を開いてください。")
        return 1
    print(f"受注・制作進捗管理: {url}\n終了するにはこの画面を閉じてください。", flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
