import html
import io
import posixpath
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta
from email.errors import HeaderParseError
from email.headerregistry import Address
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from reports import choice, display_weight, iso_date, read_rows, report, required, weight, whole


MAX_FILE_BYTES = 5 * 1024 * 1024
DEFAULT_DATES = {'B02': '2026-11-30', 'B28': '2026-11-25'}
PLACEHOLDER = re.compile(r'\{([^\W\d]\w*)\}')


def text(path):
    try:
        return path.data.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise ValueError(f'{path.name}はUTF-8で保存してください。') from error


def csv_rows(path, fields):
    try:
        yield from read_rows(text(path), fields)
    except ValueError as error:
        raise ValueError(f'{path.name} {error}') from error


def visit(entries, filename, use):
    errors = []
    for line, row in entries:
        try:
            if row is None:
                raise ValueError('列数が見出しと一致しません。')
            use(row)
        except ValueError as error:
            errors.append(f'{filename} {line}行目 {error}')
        except OverflowError:
            errors.append(f'{filename} {line}行目 日付が扱える範囲を超えています。')
    return errors


def index_rows(path, key, fields, parse):
    entries = {}

    def add(row):
        value = required(row, key)
        if value in entries:
            raise ValueError(f'{key}が重複しています。')
        entries[value] = parse(row)

    errors = visit(csv_rows(path, (key, *fields)), path.name, add)
    if errors:
        raise ValueError(errors[0])
    return entries


def csv_result(name, fields, rows, errors, summary=None):
    result = report(fields, rows, errors, summary or f'出力 {len(rows)}件')
    result['filename'] = name
    return result


def reminders(files, as_of):
    source, = files
    day = iso_date(as_of, '基準日')
    fields = ('見積番号', '顧客', '提出日', '状態', '税抜額')
    output = []

    def add(row):
        status = choice(row, '状態', ('回答待ち', '保留', '受注', '失注'))
        number, customer = (required(row, field) for field in fields[:2])
        elapsed = (day - iso_date(row['提出日'], '提出日')).days
        amount = whole(row['税抜額'], '税抜額')
        if status == '回答待ち' and elapsed >= 7:
            output.append((number, customer, elapsed, amount))

    errors = visit(csv_rows(source, fields), source.name, add)
    output.sort(key=lambda row: (-row[2], row[0]))
    return csv_result('督促一覧.csv', ('見積番号', '顧客', '経過日数', '税抜額'), output, errors,
                      f'基準日 {day} / 督促対象 {len(output)}件')


def substitute(template, values):
    def lookup(match):
        key = match[1]
        if key not in values:
            raise ValueError(f'文面の置換項目 {{{key}}} を確認してください。')
        return values[key]

    return PLACEHOLDER.sub(lookup, template)


def drafts(files, as_of):
    source, directory, template_path = files
    fields = ('納品番号', '顧客ID', '納品日')
    contact_fields = ('会社名', 'メール', '営業担当')

    def contact(row):
        name, email, owner = (required(row, field) for field in contact_fields)
        try:
            address = Address(addr_spec=email)
            if not address.username or not address.domain:
                raise ValueError
        except (HeaderParseError, ValueError) as error:
            raise ValueError('メールの形式を確認してください。') from error
        return name, email, owner

    contacts = index_rows(directory, '顧客ID', contact_fields, contact)
    subject_line, separator, rest = text(template_path).partition('\n')
    subject_line = subject_line.removesuffix('\r')
    if not separator or not subject_line.startswith(('件名：', '件名:')) or not rest.startswith(('本文：', '本文:')):
        raise ValueError('メール文面.txtは1行目を「件名：」、2行目を「本文：」で始めてください。')
    subject_template, body_template = subject_line[3:].strip(), rest[3:]
    output = []
    seen = set()

    def add(row):
        number, contact_id = (required(row, field) for field in fields[:2])
        day = iso_date(row['納品日'], '納品日')
        if number in seen:
            raise ValueError('納品番号が重複しています。')
        if contact_id not in contacts:
            raise ValueError('顧客IDが顧客台帳にありません。')
        name, email, owner = contacts[contact_id]
        values = {'納品番号': number, '会社名': name, '営業担当': owner, '納品日': str(day)}
        output.append((email, substitute(subject_template, values), substitute(body_template, values)))
        seen.add(number)

    errors = visit(csv_rows(source, fields), source.name, add)
    return csv_result('メール下書き.csv', ('宛先', '件名', '本文'), output, errors)


def worksheet_rows(path, sheet_name, fields):
    def read_xml(book, name):
        if book.getinfo(name).file_size > MAX_FILE_BYTES:
            raise ValueError('ワークシート内のデータが大きすぎます。')
        return ET.fromstring(book.read(name))

    def cell_text(node):
        return ''.join(part.text or '' for part in node.findall('.//{*}t'))

    try:
        with ZipFile(io.BytesIO(path.data)) as book:
            workbook = read_xml(book, 'xl/workbook.xml')
            sheet = next((entry for entry in workbook.findall('.//{*}sheet') if entry.get('name') == sheet_name), None)
            if sheet is None:
                raise ValueError(f'「{sheet_name}」シートがありません。')
            relation = next(value for key, value in sheet.attrib.items() if key.endswith('}id'))
            links = read_xml(book, 'xl/_rels/workbook.xml.rels')
            target = next(entry.get('Target') for entry in links if entry.get('Id') == relation)
            target = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
            shared = [cell_text(item) for item in read_xml(book, 'xl/sharedStrings.xml')] if (
                'xl/sharedStrings.xml' in book.namelist()) else []
            sheet_data = read_xml(book, target)

        rows = []
        for row in sheet_data.findall('./{*}sheetData/{*}row'):
            values = {}
            for cell in row.findall('{*}c'):
                column = re.fullmatch(r'([A-Z]+)[0-9]+', cell.get('r', ''))
                if not column:
                    raise ValueError('Excelのセル参照を読み取れません。')
                kind = cell.get('t')
                value = cell.findtext('{*}v', '')
                if kind == 's':
                    value = shared[int(value)]
                elif kind == 'inlineStr':
                    value = cell_text(cell)
                values[column[1]] = value.strip()
            if any(values.values()):
                rows.append((int(row.get('r')), values))
    except (BadZipFile, ValueError, ET.ParseError, IndexError, KeyError, StopIteration, TypeError, AttributeError) as error:
        raise ValueError(f'{path.name}を読み取れません。{error}') from error
    if not rows:
        raise ValueError(f'{path.name}に見出しがありません。')
    heading = rows[0][1]
    columns = {value: column for column, value in heading.items() if value}
    if len(columns) != sum(bool(value) for value in heading.values()):
        raise ValueError(f'{path.name}の見出しが重複しています。')
    missing = [field for field in fields if field not in columns]
    if missing:
        raise ValueError(f'{path.name}に必須列がありません（{"、".join(missing)}）。')
    for line, values in rows[1:]:
        yield line, {field: values.get(columns[field], '') for field in fields}


def activity(files, as_of):
    source, = files
    fields = ('担当', '活動種別', '所要分')
    counts = Counter()
    minutes = Counter()

    def add(row):
        key = tuple(required(row, field) for field in fields[:2])
        duration = whole(row['所要分'], '所要分')
        counts[key] += 1
        minutes[key] += duration

    errors = visit(worksheet_rows(source, '活動記録', fields), source.name, add)
    output = [(*key, counts[key], minutes[key]) for key in sorted(counts)]
    return csv_result('活動集計.csv', (*fields[:2], '件数', '合計分'), output, errors,
                      f'活動 {counts.total()}件 / 合計 {minutes.total()}分')


def win_rates(files, as_of):
    source, = files
    fields = ('見積ID', '顧客', '税抜額', '結果')
    counts = defaultdict(Counter)
    amounts = Counter()
    seen = set()

    def add(row):
        number = required(row, '見積ID')
        customer = required(row, '顧客')
        status = choice(row, '結果', ('受注', '失注', '検討中'))
        amount = whole(row['税抜額'], '税抜額')
        if number in seen:
            raise ValueError('見積IDが重複しています。')
        seen.add(number)
        counts[customer][status] += 1
        if status == '受注':
            amounts[customer] += amount

    errors = visit(csv_rows(source, fields), source.name, add)
    output = []
    for customer, stats in sorted(counts.items()):
        won = stats['受注']
        total = won + stats['失注']
        if total:
            tenths = (won * 2000 + total) // (total * 2)
            output.append((customer, total, won, f'{tenths // 10}.{tenths % 10}', amounts[customer]))
    return csv_result('受注率.csv', ('顧客', '確定件数', '受注件数', '受注率％', '受注税抜額'), output, errors,
                      f'確定 {sum(row[1] for row in output)}件 / 受注 {sum(row[2] for row in output)}件')


def follow_ups(files, as_of):
    source, = files
    fields = ('接点ID', '顧客', '担当', '接点日', 'フォロー要否')
    output = []

    def add(row):
        if choice(row, 'フォロー要否', ('要', '不要')) == '不要':
            return
        identity = tuple(required(row, field) for field in fields[:3])
        day = iso_date(row['接点日'], '接点日') + timedelta(days=7)
        if day.weekday() >= 5:
            day += timedelta(days=7 - day.weekday())
        output.append((*identity, str(day)))

    errors = visit(csv_rows(source, fields), source.name, add)
    return csv_result('フォロー予定.csv', (*fields[:3], '予定日'), output, errors)


def delivery_costs(files, as_of):
    source, rate_path = files
    rate_fields = ('通常基本料', '特急基本料')
    rates = index_rows(rate_path, '品名', rate_fields,
                       lambda row: {key: whole(row[key], key) for key in rate_fields})
    output = []

    def add(row):
        case = required(row, '案件ID')
        item = required(row, '品名')
        service = choice(row, '便種', ('通常', '特急'))
        units = whole(row['数量'], '数量')
        if item not in rates:
            raise ValueError('品名が配送基本料にありません。')
        boxes = (units + 499) // 500
        output.append((case, boxes, boxes * rates[item][f'{service}基本料']))

    errors = visit(csv_rows(source, ('案件ID', '品名', '便種', '数量')), source.name, add)
    return csv_result('配送費.csv', ('案件ID', '箱数', '配送費'), output, errors)


def sort_parcels(files, as_of):
    source, area_path = files
    areas = index_rows(area_path, '市', ('便',), lambda row: choice(row, '便', ('西', '東')))
    fields = ('配送ID', '顧客', '市', '箱数')
    routes = {'西': [], '東': []}

    def add(row):
        number, customer, city = (required(row, field) for field in fields[:3])
        boxes = whole(row['箱数'], '箱数')
        if city not in areas:
            raise ValueError('市が配送エリアにありません。')
        routes[areas[city]].append((number, customer, city, boxes))

    errors = visit(csv_rows(source, fields), source.name, add)
    for entries in routes.values():
        entries.sort(key=lambda row: row[0])
    output = [(f'{route}便', *row) for route, rows in routes.items() for row in rows]
    result = report(('便', *fields), output, errors, f'西便 {len(routes["西"])}件 / 東便 {len(routes["東"])}件')
    result['tables'] = {f'{route}便.csv': report(fields, rows, [], '') for route, rows in routes.items()}
    return result


def redeliveries(files, as_of):
    source, = files
    day = iso_date(as_of, '基準日')
    fields = ('配送ID', '顧客', '配送予定日', '状態')
    statuses = {'持戻り': '連絡後再配送', '未配達': '再配送', '配達済': '', '再配送済': ''}
    output = []

    def add(row):
        number, customer = (required(row, field) for field in fields[:2])
        planned = iso_date(row['配送予定日'], '配送予定日')
        action = statuses[choice(row, '状態', statuses)]
        if planned <= day and action:
            output.append((number, customer, str(planned), action))

    errors = visit(csv_rows(source, fields), source.name, add)
    return csv_result('再配送一覧.csv', (*fields[:3], '対応'), output, errors,
                      f'基準日 {day} / 再配送対象 {len(output)}件')


def freight(files, as_of):
    source, = files
    output = []

    def add(row):
        number = required(row, '配送ID')
        boxes = whole(row['箱数'], '箱数')
        kilograms = weight(row['1箱重量kg'], '1箱重量kg')
        price = 600 if kilograms <= 10 else 900 if kilograms <= 20 else 1300
        output.append((number, display_weight(kilograms * boxes), price * boxes))

    errors = visit(csv_rows(source, ('配送ID', '箱数', '1箱重量kg')), source.name, add)
    return csv_result('運賃.csv', ('配送ID', '合計重量kg', '運賃'), output, errors)


def delivery_details(files, as_of):
    source, template_path = files
    fields = ('納品番号', '顧客', '担当', '商品', '数量', '納品日')
    template = text(template_path)
    documents = {}

    def add(row):
        number = required(row, '納品番号')
        if not re.fullmatch(r'[A-Za-z0-9_-]+', number):
            raise ValueError('納品番号には半角英数字・ハイフン・アンダースコアを使用してください。')
        filename = f'{number}.html'
        if filename in documents:
            raise ValueError('納品番号が重複しています。')
        values = {field: html.escape(required(row, field)) for field in fields}
        iso_date(row['納品日'], '納品日')
        whole(row['数量'], '数量')
        documents[filename] = substitute(template, values)

    errors = visit(csv_rows(source, fields), source.name, add)
    result = {'summary': f'納品明細 {len(documents)}件', 'errors': errors, 'documents': documents}
    if documents:
        archive = io.BytesIO()
        with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as output:
            for name, document in documents.items():
                output.writestr(name, document)
        result['archive'] = archive.getvalue()
    return result


TASKS = {
    'B02': (reminders, ('見積台帳.csv',)),
    'B03': (drafts, ('納品予定.csv', '顧客台帳.csv', 'メール文面.txt')),
    'B04': (activity, ('業務データ.xlsx',)),
    'B07': (win_rates, ('見積結果.csv',)),
    'B09': (follow_ups, ('顧客接点.csv',)),
    'B10': (delivery_costs, ('案件.csv', '配送基本料.csv')),
    'B27': (sort_parcels, ('配送指示.csv', '配送エリア.csv')),
    'B28': (redeliveries, ('配送履歴.csv',)),
    'B29': (freight, ('荷物.csv',)),
    'B52': (delivery_details, ('納品予定.csv', '納品明細テンプレート.html')),
}


@dataclass(frozen=True)
class Upload:
    name: str
    data: bytes


def run(task, uploads, as_of=''):
    processor, names = TASKS[task]
    files = tuple(Upload(name, data) for name, data in zip(names, uploads, strict=True))
    return processor(files, as_of or DEFAULT_DATES.get(task, ''))
