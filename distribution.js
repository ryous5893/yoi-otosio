'use strict';

const distribution = (() => {
  const { readTable, readYen, readIsoDate, writeCsv, spreadsheetText } = accounting;
  const scale = 1_000_000n;

  function records(source, label, columns) {
    const { records: rows } = readTable(typeof source === 'string' ? source : source.text, label, columns, { allowEmpty: true });
    return rows.map((row, index) => {
      const line = source.lines?.[index + 1] ?? row.line;
      if (!row.validWidth) throw new Error(`${label} ${line}行の列数が見出しと一致しません。`);
      return { ...row, line };
    });
  }

  function required(row, column) {
    const value = row.get(column);
    if (!value) throw new Error(`${row.line}行の「${column}」を入力してください。`);
    return value;
  }

  function amount(row, column) {
    const parsed = readYen(row.get(column));
    if (parsed === null) throw new Error(`${row.line}行の「${column}」に0以上の整数円を指定してください。`);
    return parsed;
  }

  function decimal(row, column) {
    const value = row.get(column);
    if (!/^\d{1,12}(?:\.\d{1,6})?$/.test(value)) throw new Error(`${row.line}行の「${column}」を確認してください。`);
    const [whole, fraction = ''] = value.split('.');
    return BigInt(whole) * scale + BigInt(fraction.padEnd(6, '0'));
  }

  function day(row, column) {
    const date = readIsoDate(row.get(column));
    if (!date) throw new Error(`${row.line}行の「${column}」に有効な日付を指定してください。`);
    return date;
  }

  function indexed(rows, column, label) {
    const index = new Map();
    for (const row of rows) {
      const key = required(row, column);
      if (index.has(key)) throw new Error(`${label} ${row.line}行の「${column}」が重複しています。`);
      index.set(key, row);
    }
    return index;
  }

  function aggregate(entries, key, value) {
    const groups = new Map();
    for (const entry of entries) {
      const columns = key(entry);
      const identifier = JSON.stringify(columns);
      if (!groups.has(identifier)) groups.set(identifier, { columns, count: 0, total: 0n });
      const group = groups.get(identifier);
      group.count += 1;
      group.total += value(entry);
    }
    return [...groups.values()];
  }

  function result(sourceCount, rows, amountColumn, detail = '') {
    const total = amountColumn === undefined ? null : rows.reduce((sum, row) => sum + row[amountColumn], 0n);
    return { sourceCount, rows, total, detail };
  }

  function quote(book) {
    const prices = records(book.get('商品単価'), '商品単価', ['商品コード', '品名', '税抜単価']);
    const byCode = indexed(prices, '商品コード', '商品単価');
    const source = records(book.get('見積依頼'), '見積依頼', ['見積番号', '顧客', '商品コード', '数量', '値引率％']);
    const rows = source.map(row => {
      const price = byCode.get(required(row, '商品コード'));
      if (!price) throw new Error(`見積依頼 ${row.line}行の商品コードが商品単価にありません。`);
      const discount = decimal(row, '値引率％');
      if (discount > 100n * scale) throw new Error(`見積依頼 ${row.line}行の値引率を確認してください。`);
      const units = decimal(row, '数量');
      const net = units * decimal(price, '税抜単価') * (100n * scale - discount) / (100n * scale ** 3n);
      const tax = net / 10n;
      return [row.get('見積番号'), row.get('顧客'), price.get('品名'), row.get('数量'), net, tax, net + tax];
    });
    return result(source.length, rows, 6);
  }

  function billing(source) {
    const data = records(source, '請求明細', ['顧客', '税抜額', '税率％']);
    const groups = aggregate(data, row => {
      const rate = decimal(row, '税率％');
      if (rate > 100n * scale) throw new Error(`${row.line}行の税率を確認してください。`);
      return [required(row, '顧客'), accounting.decimalText(rate)];
    }, row => amount(row, '税抜額'));
    const rows = groups.map(({ columns, total }) => {
      const [whole, fraction = ''] = columns[1].split('.');
      const rate = BigInt(whole) * scale + BigInt(fraction.padEnd(6, '0'));
      const tax = total * rate / (100n * scale);
      return [...columns, total, tax, total + tax];
    });
    return result(data.length, rows, 4);
  }

  function payments(book) {
    const bills = records(book.get('請求'), '請求', ['請求ID', '顧客', '請求金額']);
    const deposits = records(book.get('入金'), '入金', ['請求ID', '入金金額']);
    const billIndex = indexed(bills, '請求ID', '請求');
    const receipts = new Map(aggregate(deposits, row => [required(row, '請求ID')], row => amount(row, '入金金額'))
      .map(group => [group.columns[0], group.total]));
    const rows = bills.map(row => {
      const id = row.get('請求ID');
      const billed = amount(row, '請求金額');
      const paid = receipts.get(id) ?? 0n;
      const difference = billed - paid;
      const state = paid === 0n ? '未入金' : difference === 0n ? '消込済' : difference > 0n ? '一部入金' : '過入金';
      return [id, row.get('顧客'), billed, paid, difference, state];
    });
    const states = aggregate(rows, row => [row[5]], () => 0n).map(group => `${group.columns[0]} ${group.count}件`);
    const unmatched = deposits.filter(row => !billIndex.has(row.get('請求ID')));
    const warnings = unmatched.length ? [`対応する請求がない入金が${unmatched.length}行あります（入金シート ${unmatched.map(row => row.line).join('、')}行）。`] : [];
    return { ...result(bills.length + deposits.length, rows, undefined, states.join('、')), warnings };
  }

  function receivables(source, options) {
    const cutoff = readIsoDate(options.cutoff);
    if (!cutoff) throw new Error('基準日を指定してください。');
    const data = records(source, '売掛明細', ['顧客', '金額', '状態', '入金期限']);
    const overdue = data.filter(row => {
      const state = row.get('状態');
      if (state !== '入金済' && state !== '未入金') throw new Error(`${row.line}行の「状態」に入金済または未入金を指定してください。`);
      return day(row, '入金期限') < cutoff && state === '未入金';
    });
    const groups = aggregate(overdue, row => [required(row, '顧客')], row => amount(row, '金額'));
    return result(data.length, groups.map(group => [...group.columns, group.count, group.total]), 2, `期限超過 ${overdue.length}件`);
  }

  function approval(source) {
    const data = records(source, '経費申請', ['申請ID', '社員', '費目', '金額', '領収書']);
    const rows = [];
    for (const row of data) {
      const value = amount(row, '金額');
      const reasons = [];
      const receipt = row.get('領収書');
      if (receipt !== 'あり' && receipt !== 'なし') throw new Error(`${row.line}行の「領収書」を確認してください。`);
      if (receipt === 'なし') reasons.push('領収書なし');
      if (row.get('費目') === '会議費' && value >= 2000n) reasons.push('会議費上限確認');
      if (reasons.length) rows.push([row.get('申請ID'), row.get('社員'), value, reasons.join('・')]);
    }
    return result(data.length, rows, 2);
  }

  function duplicates(source) {
    const data = records(source, '仕入請求', ['伝票ID', '仕入先', '請求日', '請求額']);
    const groups = new Map();
    for (const row of data) {
      const columns = [required(row, '仕入先'), day(row, '請求日'), amount(row, '請求額')];
      const key = JSON.stringify(columns.map(String));
      if (!groups.has(key)) groups.set(key, { columns, ids: [] });
      groups.get(key).ids.push(required(row, '伝票ID'));
    }
    const found = [...groups.values()].filter(group => group.ids.length > 1);
    return result(data.length, found.map(({ columns, ids }) => [...columns, ids.length, ids.sort().join(';')]), undefined,
      `候補明細 ${found.reduce((sum, group) => sum + group.ids.length, 0)}件`);
  }

  function expense(source) {
    const data = records(source, '経費明細', ['部署', '費目', '金額']);
    const groups = aggregate(data, row => [required(row, '部署'), required(row, '費目')], row => amount(row, '金額'));
    return result(data.length, groups.map(group => [...group.columns, group.total]), 2);
  }

  function schedules(source, options) {
    const firstDay = readIsoDate(`${options.month ?? ''}-01`);
    if (!firstDay) throw new Error('締め月を指定してください。');
    function monthEnd(offset) {
      const date = new Date(`${firstDay}T00:00:00Z`);
      date.setUTCMonth(date.getUTCMonth() + offset + 1, 0);
      if (date.getUTCFullYear() > 9999) throw new Error('支払予定月が計算できる範囲を超えています。');
      return date.toISOString().slice(0, 10);
    }
    const terms = new Map([['月末締め翌月末', monthEnd(1)], ['月末締め翌々月末', monthEnd(2)]]);
    const data = records(source, '仕入明細', ['仕入先', '金額', '支払条件']);
    const groups = aggregate(data, row => {
      const payment = terms.get(row.get('支払条件'));
      if (!payment) throw new Error(`${row.line}行の「支払条件」を確認してください。`);
      return [required(row, '仕入先'), payment];
    }, row => amount(row, '金額'));
    return result(data.length, groups.map(group => [...group.columns, group.total]), 2);
  }

  function reconcile(book) {
    const bills = records(book.get('請求書台帳'), '請求書台帳', ['請求ID', '請求額']);
    const posted = records(book.get('会計登録'), '会計登録', ['請求ID', '登録額']);
    const left = indexed(bills, '請求ID', '請求書台帳');
    const right = indexed(posted, '請求ID', '会計登録');
    const rows = [];
    for (const id of new Set([...left.keys(), ...right.keys()])) {
      const billed = left.has(id) ? amount(left.get(id), '請求額') : '';
      const recorded = right.has(id) ? amount(right.get(id), '登録額') : '';
      if (billed !== recorded) rows.push([id, billed, recorded, billed === '' ? '請求書なし' : recorded === '' ? '会計未登録' : '金額不一致']);
    }
    return result(bills.length + posted.length, rows);
  }

  function settlement(source) {
    const data = records(source, '精算明細', ['社員', '支払方法', '金額']);
    const groups = aggregate(data, row => [required(row, '社員'), required(row, '支払方法')], row => amount(row, '金額'));
    return result(data.length, groups.map(group => [...group.columns, group.count, group.total]), 3);
  }

  function xmlInvoices(source) {
    const root = sourceFiles.parseXml(source, '仕入請求').documentElement;
    if (root.localName !== 'invoices') throw new Error('仕入請求XMLのルート要素は「invoices」を指定してください。');
    const invoices = [...root.children].filter(element => element.localName === 'invoice');
    if (root.getElementsByTagNameNS('*', 'invoice').length !== invoices.length) {
      throw new Error('仕入請求XMLの invoice 要素は invoices の直下に配置してください。');
    }
    const rows = invoices.map((invoice, index) => {
      const data = new Map();
      for (const field of ['vendor', 'date', 'amount']) {
        const matches = [...invoice.children].filter(child => child.localName === field);
        if (matches.length !== 1 || matches[0].childElementCount) throw new Error(`XML ${index + 1}件目の「${field}」を確認してください。`);
        data.set(field, matches[0].textContent.trim());
      }
      const id = invoice.getAttribute('id')?.trim();
      if (!id) throw new Error(`XML ${index + 1}件目の「id」を入力してください。`);
      if (!data.get('vendor')) throw new Error(`XML ${index + 1}件目の「vendor」を入力してください。`);
      const date = readIsoDate(data.get('date'));
      const value = readYen(data.get('amount'));
      if (!date || value === null) throw new Error(`XML ${index + 1}件目の「date」または「amount」を確認してください。`);
      return [id, data.get('vendor'), date.replaceAll('-', ''), value];
    });
    return result(invoices.length, rows, 3);
  }

  const workflows = {
    B01: { title: '見積金額の算出', input: '業務データ.xlsx', sheets: ['見積依頼', '商品単価'], output: '見積明細.csv',
      columns: ['見積番号', '顧客', '品名', '数量', '税抜額', '税額', '税込額'], calculate: quote },
    B31: { title: '税率別の請求金額計算', input: '請求明細.csv', output: '税率別請求.csv',
      columns: ['顧客', '税率％', '税抜合計', '税額', '税込合計'], calculate: billing },
    B32: { title: '請求と入金の消込', input: '業務データ.xlsx', sheets: ['請求', '入金'], output: '消込結果.csv',
      columns: ['請求ID', '顧客', '請求額', '入金合計', '差額', '状態'], calculate: payments },
    B33: { title: '期限超過の売掛金集計', input: '売掛明細.csv', output: '期限超過集計.csv',
      columns: ['顧客', '件数', '合計金額'], calculate: receivables },
    B34: { title: '経費精算の承認対象確認', input: '経費申請.csv', output: '要確認.csv',
      columns: ['申請ID', '社員', '金額', '理由'], calculate: approval },
    B35: { title: '二重請求候補の検出', input: '仕入請求.csv', output: '二重請求候補.csv',
      columns: ['仕入先', '請求日', '請求額', '件数', '伝票ID一覧'], calculate: duplicates },
    B36: { title: '部署別経費の月次集計', input: '経費明細.csv', output: '部署別経費.csv',
      columns: ['部署', '費目', '金額合計'], calculate: expense },
    B37: { title: '仕入先の支払予定日作成', input: '仕入明細.csv', output: '支払予定.csv',
      columns: ['仕入先', '支払予定日', '支払金額'], calculate: schedules },
    B38: { title: '請求書と会計登録額の突合', input: '業務データ.xlsx', sheets: ['請求書台帳', '会計登録'], output: '突合エラー.csv',
      columns: ['請求ID', '請求額', '登録額', '理由'], calculate: reconcile },
    B40: { title: '支払方法別の精算明細作成', input: '精算明細.csv', output: '精算集計.csv',
      columns: ['社員', '支払方法', '件数', '合計額'], calculate: settlement },
    B57: { title: '仕入先XMLの会計取込形式変換', input: '仕入請求.xml', output: '会計取込.csv',
      columns: ['伝票番号', '仕入先', '請求日', '金額'], calculate: xmlInvoices },
  };

  function resultCsv(workflow, calculation) {
    return writeCsv([workflow.columns, ...calculation.rows.map(row => row.map(cell => typeof cell === 'string' ? spreadsheetText(cell) : cell))]);
  }

  return { workflows, resultCsv };
})();
