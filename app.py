import argparse
import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from delivery import generate
from reports import REPORTS, export_csv


ROOT = Path(__file__).resolve().parent
MAX_UPLOAD = 5 * 1024 * 1024


class DeliveryHandler(BaseHTTPRequestHandler):
    def send_content(self, code, content_type, data):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code, payload):
        self.send_content(code, 'application/json; charset=utf-8', json.dumps(payload, ensure_ascii=False).encode())

    def do_GET(self):
        if self.path == '/':
            self.send_content(200, 'text/html; charset=utf-8', (ROOT / 'index.html').read_bytes())
        elif self.path == '/sample.csv':
            self.send_content(200, 'text/csv; charset=utf-8', (ROOT / 'samples' / 'delivery.csv').read_bytes())
        elif self.path in SAMPLE_PATHS:
            self.send_content(200, 'text/csv; charset=utf-8', SAMPLE_PATHS[self.path].read_bytes())
        else:
            self.send_error(404)

    def do_POST(self):
        report_id = self.path.removeprefix('/reports/') if self.path.startswith('/reports/') else ''
        if self.path != '/generate' and report_id not in REPORTS:
            self.send_error(404)
            return
        expected_type = 'application/json' if report_id else 'application/octet-stream'
        if self.headers.get_content_type() != expected_type:
            self.send_json(415, {'error': 'CSVファイルを選択してください。'})
            return
        length = self.headers.get('Content-Length', '')
        if not length.isascii() or not length.isdecimal() or len(length) > 8:
            self.send_json(400, {'error': 'CSVファイルのサイズを取得できません。'})
            return
        if int(length) > MAX_UPLOAD:
            self.send_json(413, {'error': 'CSVファイルは5 MiB以下にしてください。'})
            return
        try:
            source = self.rfile.read(int(length)).decode('utf-8-sig')
        except UnicodeDecodeError:
            self.send_json(400, {'error': 'CSVをUTF-8形式（BOM付き可）で保存してください。'})
            return
        if report_id:
            self.send_report(report_id, source)
            return
        try:
            previews, errors, archive = generate(source)
        except ValueError as error:
            self.send_json(400, {'error': str(error)})
            return
        self.send_json(200, {'deliveries': previews, 'errors': errors,
                             'zip': base64.b64encode(archive).decode('ascii') if previews else None})

    def send_report(self, report_id, source):
        try:
            options = json.loads(source)
            if not isinstance(options, dict) or not isinstance(options.get('source'), str) or any(
                    not isinstance(options.get(key, ''), str) for key in ('asOf', 'holidays', 'rates')):
                raise ValueError('CSVファイルと入力項目を確認してください。')
            result = REPORTS[report_id](options['source'], options)
        except json.JSONDecodeError:
            self.send_json(400, {'error': 'CSVファイルと入力項目を確認してください。'})
            return
        except ValueError as error:
            self.send_json(400, {'error': str(error)})
            return
        result['csv'] = base64.b64encode(export_csv(result)).decode('ascii')
        self.send_json(200, result)


SAMPLE_PATHS = {f'/samples/{report_id}.csv': ROOT / 'samples' / f'{report_id}.csv' for report_id in REPORTS}
SAMPLE_PATHS['/samples/B29-rates.csv'] = ROOT / 'samples' / 'B29-rates.csv'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='営業・納品管理')
    parser.add_argument('--port', type=int, default=8000)
    options = parser.parse_args()
    with ThreadingHTTPServer(('127.0.0.1', options.port), DeliveryHandler) as server:
        print(f'http://127.0.0.1:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
