import csv
import io
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal


def read_rows(source, fields):
    reader = csv.reader(io.StringIO(source.removeprefix('\ufeff'), newline=''), strict=True)
    try:
        headers = [field.strip() for field in next(reader, [])]
        if len(headers) != len(set(headers)) or '' in headers:
            raise ValueError('1行目の列名に重複または空欄があります。')
        missing = [field for field in fields if field not in headers]
        if missing:
            raise ValueError(f'1行目に必須列がありません（{"、".join(missing)}）。')
        while True:
            line = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if not any(value.strip() for value in values):
                continue
            if len(values) != len(headers):
                yield line, None
            else:
                yield line, dict(zip(headers, (value.strip() for value in values)))
    except csv.Error as error:
        raise ValueError(f'{max(reader.line_num, 1)}行目付近のCSVを読み取れません。引用符を確認してください。') from error


def required(row, key):
    value = row[key]
    if not value:
        raise ValueError(f'{key}が空欄です。')
    return value


def choice(row, key, choices):
    value = row[key]
    if value not in choices:
        raise ValueError(f'{key}は「{"」「".join(choices)}」から指定してください。')
    return value


def iso_date(value, key):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except ValueError:
        pass
    raise ValueError(f'{key}はYYYY-MM-DDで入力してください。')


def whole(value, key):
    if not re.fullmatch(r'[0-9]{1,12}', value):
        raise ValueError(f'{key}は12桁以内の半角の非負整数で入力してください。')
    return int(value)


def weight(value, key):
    if not re.fullmatch(r'[0-9]{1,9}(\.[0-9]{1,6})?', value) or Decimal(value) <= 0:
        raise ValueError(f'{key}は正の半角数値で入力してください（整数部9桁・小数部6桁まで）。')
    return Decimal(value)


def display_weight(value):
    return format(value.normalize(), 'f')


def quote_status(row):
    status = row['回答結果']
    if status == '':
        return '未回答'
    return choice(row, '回答結果', ('未回答', '受注', '失注'))


def reminders(source, options):
    as_of = iso_date(options.get('asOf', ''), '基準日')
    output = []
    counts = Counter()
    seen = set()

    def add(row):
        quote = required(row, '見積番号')
        customer = required(row, '顧客名')
        case = required(row, '案件番号')
        due = iso_date(row['回答期限'], '回答期限')
        status = quote_status(row)
        excluded = choice(row, '督促除外', ('対象', '除外'))
        if quote in seen:
            raise ValueError(f'見積番号 {quote} が重複しています。')
        seen.add(quote)
        if status != '未回答':
            counts['回答済み'] += 1
        elif excluded == '除外':
            counts['除外済み'] += 1
            output.append((quote, case, customer, str(due), '除外済み', row.get('除外理由', '')))
        elif due > as_of:
            counts['期限前'] += 1
        else:
            counts['督促対象'] += 1
            output.append((quote, case, customer, str(due), '督促対象', ''))

    fields = ('見積番号', '案件番号', '顧客名', '回答期限', '回答結果', '督促除外')
    errors = process_rows(source, fields, add)
    output.sort(key=lambda row: (row[4] != '督促対象', row[3], row[0]))
    return report((*fields[:4], '判定', '除外理由'), output, errors,
                  f'基準日 {as_of} / ' + count_summary(counts, ('督促対象', '除外済み', '期限前', '回答済み')))


def weekly_activity(source, options):
    counts = Counter()

    def add(row):
        owner = required(row, '担当者')
        activity = iso_date(row['活動日'], '活動日')
        start = activity - timedelta(days=activity.weekday())
        end = start + timedelta(days=6)
        counts[(start, end, owner)] += 1

    errors = process_rows(source, ('活動日', '担当者'), add)
    totals = Counter()
    output = []
    for (start, end, owner), count in sorted(counts.items()):
        totals[(start, end)] += count
        output.append((str(start), str(end), '担当者別', owner, count))
    for (start, end), count in totals.items():
        output.append((str(start), str(end), '週合計', '', count))
    output.sort(key=lambda row: (row[0], row[2] == '週合計', row[3]))
    if output:
        output.append(('', '', '総合計', '', counts.total()))
    return report(('週開始日', '週終了日', '集計区分', '担当者', '活動件数'), output, errors,
                  f'{len(totals)}週間 / 活動 {counts.total()}件')


def win_rate(source, options):
    customers = defaultdict(Counter)
    seen = set()

    def add(row):
        quote = required(row, '見積番号')
        customer = required(row, '顧客名')
        status = quote_status(row)
        if quote in seen:
            raise ValueError(f'見積番号 {quote} が重複しています。')
        seen.add(quote)
        customers[customer][status] += 1

    errors = process_rows(source, ('見積番号', '顧客名', '回答結果'), add)
    output = []
    for customer, counts in sorted(customers.items()):
        won = counts['受注']
        lost = counts['失注']
        denominator = won + lost
        if denominator:
            # 四捨五入で小数第1位まで表示する。
            tenths = (won * 2000 + denominator) // (denominator * 2)
            rate = f'{tenths // 10}.{tenths % 10}%'
        else:
            rate = '対象なし'
        output.append((customer, won, lost, denominator, counts['未回答'], rate))
    return report(('顧客名', '受注件数', '失注件数', '母数（確定件数）', '未確定件数', '受注率'), output,
                  errors, f'{len(customers)}顧客 / 見積 {len(seen)}件')


def follow_ups(source, options):
    holidays = {iso_date(value, '休日') for value in options.get('holidays', '').split()}
    fields = ('案件番号', '顧客名', '起算日', '加算日数', '休日ルール')
    rules = {'調整なし': 0, '翌営業日': 1, '前営業日': -1}
    output = []

    def add(row):
        case = required(row, '案件番号')
        customer = required(row, '顧客名')
        start = iso_date(row['起算日'], '起算日')
        days = whole(row['加算日数'], '加算日数')
        rule = choice(row, '休日ルール', rules)
        step = rules[rule]
        candidate = start + timedelta(days=days)
        planned = candidate
        while step and (planned.weekday() >= 5 or planned in holidays):
            planned += timedelta(days=step)
        output.append((case, customer, str(start), days, rule, str(candidate), str(planned)))

    errors = process_rows(source, fields, add)
    return report((*fields, '調整前予定日', 'フォロー予定日'), output, errors, f'予定日 {len(output)}件')


def delivery_estimates(source, options):
    entries = []
    totals = Counter()
    fields = ('案件番号', '配送条件', '数量', '単価円', '追加料金円')

    def add(row):
        case = required(row, '案件番号')
        condition = required(row, '配送条件')
        quantity = whole(row['数量'], '数量')
        price = whole(row['単価円'], '単価円')
        surcharge = whole(row.get('追加料金円') or '0', '追加料金円')
        amount = quantity * price + surcharge
        totals[case] += amount
        entries.append((case, condition, quantity, price, surcharge, amount))

    errors = process_rows(source, fields[:4], add)
    output = [('明細', *entry[:-1], str(entry[-1])) for entry in entries]
    output.extend(('案件合計', case, '', '', '', '', str(amount)) for case, amount in totals.items())
    output.sort(key=lambda row: (row[1], row[0] == '案件合計'))
    return report(('行区分', *fields, '見積額円'), output, errors,
                  f'{len(totals)}案件 / {len(entries)}明細 / 合計 {totals.total():,}円')


def sort_parcels(source, options):
    fields = ('出荷番号', '荷物番号', '配送便')
    entries = []
    counts = Counter()
    seen = set()

    def add(row):
        shipment = required(row, '出荷番号')
        parcel = required(row, '荷物番号')
        route = row['配送便']
        if (shipment, parcel) in seen:
            raise ValueError(f'出荷番号 {shipment} の荷物番号 {parcel} が重複しています。')
        seen.add((shipment, parcel))
        counts[route] += 1
        entries.append((shipment, parcel, route))

    errors = process_rows(source, fields, add)
    entries.sort(key=lambda entry: (not entry[2], entry[2], entry[0], entry[1]))
    output = [('荷物', shipment, parcel, route, '割当済み' if route else '割当漏れ', '')
              for shipment, parcel, route in entries]
    output.extend(('便別集計', '', '', route, '割当済み' if route else '割当漏れ', counts[route])
                  for route in sorted(counts, key=lambda route: (not route, route)))
    unassigned = counts.get('', 0)
    routes = len(counts) - bool(unassigned)
    return report(('行区分', *fields, '割当状況', '便別件数'), output, errors,
                  f'{routes}便 / 割当済み {len(entries) - unassigned}件 / 割当漏れ {unassigned}件')


def redeliveries(source, options):
    fields = ('出荷番号', '納品先', '配送日', '更新順', '配送状況')
    history = defaultdict(dict)
    blocked = set()

    def add(row):
        shipment = required(row, '出荷番号')
        try:
            customer = required(row, '納品先')
            delivered = iso_date(row['配送日'], '配送日')
            order = whole(row['更新順'], '更新順')
            status = choice(row, '配送状況', ('配送予定', '未納品', '納品済み', '再配送済み'))
        except ValueError:
            blocked.add(shipment)
            raise
        entry = (customer, status)
        key = (delivered, order)
        previous = history[shipment].get(key)
        if previous is not None and previous != entry:
            blocked.add(shipment)
            raise ValueError(f'出荷番号 {shipment} の同じ配送日・更新順に異なる記録があります。')
        history[shipment][key] = entry

    errors = process_rows(source, fields, add)
    counts = Counter()
    output = []
    for shipment, entries in sorted(history.items()):
        if shipment in blocked:
            continue
        delivered, order = max(entries)
        customer, status = entries[(delivered, order)]
        counts[status] += 1
        if status == '未納品':
            output.append((shipment, customer, str(delivered), order, status))
    output.sort(key=lambda row: (row[2], row[3], row[0]))
    return report(fields, output, errors, count_summary(counts, ('未納品', '再配送済み', '納品済み', '配送予定')))


def freight(source, options):
    fields = ('出荷番号', '荷物番号', '重量kg')
    rates = {}
    entries = []
    seen = set()

    def add_rate(row):
        limit = weight(row['上限kg'], '上限kg')
        price = whole(row['運賃円'], '運賃円')
        if limit in rates:
            raise ValueError(f'運賃表の上限kg {display_weight(limit)} が重複しています。')
        rates[limit] = price

    rate_source = options.get('rates', '')
    if rate_source.strip():
        errors = process_rows(rate_source, ('上限kg', '運賃円'), add_rate)
        if errors:
            raise ValueError(f'運賃表を確認してください。{errors[0]}')
    tiers = sorted(rates)

    def add(row):
        shipment = required(row, '出荷番号')
        parcel = required(row, '荷物番号')
        amount = weight(row['重量kg'], '重量kg')
        if (shipment, parcel) in seen:
            raise ValueError(f'出荷番号 {shipment} の荷物番号 {parcel} が重複しています。')
        seen.add((shipment, parcel))
        limit = next((limit for limit in tiers if amount <= limit), None)
        entries.append((shipment, parcel, display_weight(amount), display_weight(limit) if limit else '',
                        rates[limit] if limit else '', '設定済み' if limit else '料金未設定'))

    errors = process_rows(source, fields, add)
    missing = sum(row[-1] == '料金未設定' for row in entries)
    total = sum(row[4] for row in entries if row[-1] == '設定済み')
    return report((*fields, '適用上限kg', '運賃円', '判定'), entries, errors,
                  f'設定済み {len(entries) - missing}件 / 料金未設定 {missing}件 / 設定済み運賃合計 {total:,}円')


def process_rows(source, fields, add):
    errors = []
    for line, row in read_rows(source, fields):
        if row is None:
            errors.append(f'{line}行目の列数が見出しと一致しません。')
            continue
        try:
            add(row)
        except ValueError as error:
            errors.append(f'{line}行目 {error}')
        except OverflowError:
            errors.append(f'{line}行目 日付が扱える範囲を超えています。')
    return errors


def count_summary(counts, labels):
    return ' / '.join(f'{label} {counts[label]}件' for label in labels)


def report(headers, rows, errors, summary):
    return {'headers': headers, 'rows': rows, 'errors': errors, 'summary': summary}


def spreadsheet_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def export_csv(result):
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(result['headers'])
    writer.writerows([spreadsheet_cell(value) for value in row] for row in result['rows'])
    return output.getvalue().encode('utf-8-sig')


REPORTS = {
    'B02': reminders,
    'B04': weekly_activity,
    'B07': win_rate,
    'B09': follow_ups,
    'B10': delivery_estimates,
    'B27': sort_parcels,
    'B28': redeliveries,
    'B29': freight,
}
