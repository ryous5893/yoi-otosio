import csv
import html
import io
from datetime import date
from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from zipfile import ZIP_DEFLATED, ZipFile


DELIVERY_FIELDS = ('顧客名', '納品先', '宛先メール', '納品日', '発行元')
REQUIRED_FIELDS = ('出荷番号', *DELIVERY_FIELDS, '受注番号', '商品名', '今回納品数')
QUANTITY_FIELDS = ('受注部数', '今回納品数', '前回までの累計納品数', '残数')


def read_schedule(source):
    rows = csv.reader(io.StringIO(source.removeprefix('\ufeff'), newline=''), strict=True)
    deliveries = {}
    blocked = set()
    errors = []
    try:
        headers = [name.strip() for name in next(rows, [])]
        if len(headers) != len(set(headers)) or '' in headers:
            raise ValueError('1行目の列名に重複または空欄があります。')
        missing = [name for name in REQUIRED_FIELDS if name not in headers]
        if missing:
            raise ValueError(f'1行目に必須列がありません（{"、".join(missing)}）。')
        shipment_index = headers.index('出荷番号')

        while True:
            line = rows.line_num + 1
            values = next(rows, None)
            if values is None:
                break
            if not any(value.strip() for value in values):
                continue
            shipment = values[shipment_index].strip() if shipment_index < len(values) else ''
            if len(values) != len(headers):
                errors.append(f'{line}行目の列数が見出しと一致しません。')
                blocked.add(shipment)
                continue
            row = dict(zip(headers, (value.strip() for value in values)))
            problems = validate_row(row)
            if problems:
                errors.append(f'{line}行目（{shipment or "出荷番号なし"}） {"、".join(problems)}')
                blocked.add(shipment)
                continue
            details = deliveries.setdefault(shipment, [])
            if details:
                changed = [field for field in DELIVERY_FIELDS if row[field] != details[0][field]]
                if changed:
                    errors.append(f'{line}行目（{shipment}） 同じ出荷番号で{"、".join(changed)}が一致しません。')
                    blocked.add(shipment)
            details.append(row)
    except csv.Error as error:
        raise ValueError(f'{max(rows.line_num, 1)}行目付近のCSVを読み取れません。引用符を確認してください。') from error

    return {key: details for key, details in deliveries.items() if key not in blocked}, errors


def validate_row(row):
    problems = [f'{name}が空欄' for name in REQUIRED_FIELDS if not row[name]]
    for name in ('納品日', '次回予定日'):
        value = row.get(name)
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                problems.append(f'{name}はYYYY-MM-DDで入力')
    for name in QUANTITY_FIELDS:
        value = row.get(name)
        if value and not (value.isascii() and value.isdecimal()):
            problems.append(f'{name}は0以上の整数で入力')
    if row['宛先メール']:
        try:
            address = Address(addr_spec=row['宛先メール'])
            if not address.username or not address.domain:
                raise ValueError
        except (HeaderParseError, ValueError):
            problems.append('宛先メールの形式を確認')
    for name in ('顧客名', '納品先', '出荷番号'):
        if '\n' in row[name] or '\r' in row[name]:
            problems.append(f'{name}に改行があります')
    return problems


def delivery_html(shipment, rows):
    first = rows[0]
    escape = html.escape
    fields = ('受注番号', '商品名', '仕様', '受注部数', '今回納品数', '前回までの累計納品数',
              '残数', '納品日', '次回予定日', '備考')
    summary = ''.join(f'<dt>{field}</dt><dd>{escape(first[field])}</dd>'
                      for field in ('顧客名', '納品先', '発行元', '納品日'))
    headers = ''.join(f'<th scope="col">{field}</th>' for field in fields)
    body = ''.join('<tr>' + ''.join(f'<td>{escape(row.get(field, ""))}</td>' for field in fields) + '</tr>'
                   for row in rows)
    return f'''<!doctype html>
<html lang="ja"><meta charset="utf-8"><title>納品明細 {escape(shipment)}</title>
<style>
body {{font: 15px/1.6 system-ui, sans-serif; margin: 2rem; color: #172923}}
dl {{display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem}}
dd {{margin: 0}} table {{border-collapse: collapse; width: 100%}}
th, td {{border: 1px solid #9aa9a2; padding: .45rem; text-align: left; white-space: pre-wrap}}
th {{background: #eef3ef}}
</style>
<h1>納品明細</h1>
<p>出荷番号 {escape(shipment)}</p>
<dl>{summary}</dl>
<table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table></html>
'''


def delivery_draft(shipment, rows):
    first = rows[0]
    items = '\n'.join(f'・{row["商品名"]}（受注番号 {row["受注番号"]}） {row["今回納品数"]}' for row in rows)
    body = (f'{first["顧客名"]} {first["納品先"]} ご担当者様\n\n'
            f'いつもお世話になっております。{first["発行元"]}です。\n'
            f'{first["納品日"]}の納品予定をご案内いたします。\n\n'
            f'出荷番号 {shipment}\n納品先 {first["納品先"]}\n\n{items}\n\n'
            'どうぞよろしくお願いいたします。\n')
    message = EmailMessage(policy=policy.SMTP)
    message['X-Unsent'] = '1'
    message['To'] = Address(addr_spec=first['宛先メール'])
    message['Subject'] = f'【納品のご案内】{first["納品日"]}（出荷番号 {shipment}）'
    message.set_content(body)
    return message, body


def generate(source):
    deliveries, errors = read_schedule(source)
    archive = io.BytesIO()
    previews = []
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as output:
        for index, (shipment, rows) in enumerate(deliveries.items(), 1):
            filename = f'{index:03d}'
            document = delivery_html(shipment, rows)
            message, body = delivery_draft(shipment, rows)
            output.writestr(f'{filename}/納品明細.html', document)
            output.writestr(f'{filename}/納品案内.eml', message.as_bytes())
            previews.append({'shipment': shipment, 'destination': rows[0]['納品先'], 'items': len(rows),
                             'folder': filename, 'to': str(message['To']), 'subject': str(message['Subject']),
                             'body': body, 'html': document})
    return previews, errors, archive.getvalue()
