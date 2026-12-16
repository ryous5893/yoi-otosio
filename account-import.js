'use strict';

const accountImport = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, readIsoDate, spreadsheetText, writeCsv, decodeXml } = shared;
  const requiredFields = ['仕入先コード', '請求番号', '請求日', '請求額'];
  const optionalFields = ['消費税額', '通貨', '摘要'];
  const defaultMapping = [
    '項目,XMLパス,出力列',
    '仕入先コード,/Invoice/Supplier/Code,取引先コード',
    '請求番号,/Invoice/InvoiceNumber,請求書番号',
    '請求日,/Invoice/InvoiceDate,請求日',
    '請求額,/Invoice/TotalAmount,請求金額',
    '消費税額,/Invoice/TaxAmount,消費税額',
    '通貨,/Invoice/TotalAmount/@currency,通貨',
    '摘要,/Invoice/Description,摘要',
  ].join('\n');
  const tagName = /^[\p{L}_][\p{L}\p{N}\p{M}_.-]*$/u;
  function readMapping(source) {
    const { records } = readTable(source, '項目対応', ['項目', 'XMLパス', '出力列']);
    const fields = new Set();
    const columns = new Set();
    const mapping = records.map(row => {
      const field = row.get('項目');
      const path = row.get('XMLパス');
      const column = row.get('出力列');
      if (!row.validWidth) throw new Error(`項目対応 ${row.line}行目の列数を確認してください。`);
      if (![...requiredFields, ...optionalFields].includes(field)) throw new Error(`項目対応 ${row.line}行目の項目「${field}」は未対応です。`);
      if (fields.has(field)) throw new Error(`項目「${field}」の指定が重複しています。`);
      if (!column || columns.has(column) || spreadsheetText(column) !== column) {
        throw new Error(`項目対応 ${row.line}行目の出力列が空欄、重複、または無効です。`);
      }
      const [, ...parts] = path.split('/');
      const attribute = parts.at(-1)?.startsWith('@') ? parts.pop().slice(1) : null;
      if (!path.startsWith('/') || !parts.length || parts.some(part => !tagName.test(part))
        || (attribute !== null && !tagName.test(attribute))) {
        throw new Error(`項目対応 ${row.line}行目は /Invoice/Amount のような絶対パスで指定してください。`);
      }
      fields.add(field);
      columns.add(column);
      return { field, path, column, parts, attribute };
    });
    const missing = requiredFields.filter(field => !fields.has(field));
    if (missing.length) throw new Error(`項目対応に「${missing.join('」「')}」がありません。`);
    return mapping;
  }

  function readValue(root, mapping) {
    const [rootName, ...parts] = mapping.parts;
    if (root.localName !== rootName) return '';
    let node = root;
    for (const key of parts) {
      const matches = Array.from(node.children).filter(child => child.localName === key);
      if (!matches.length) return '';
      if (matches.length > 1) throw new Error(`${mapping.field}のパス「${mapping.path}」が複数の要素に一致します。`);
      [node] = matches;
    }
    if (mapping.attribute) {
      const matches = Array.from(node.attributes).filter(attribute => attribute.localName === mapping.attribute);
      if (matches.length > 1) throw new Error(`${mapping.field}のパス「${mapping.path}」が複数の属性に一致します。`);
      return matches[0]?.value.trim() ?? '';
    }
    if (node.childElementCount) throw new Error(`${mapping.field}のパス「${mapping.path}」に子要素があります。`);
    return node.textContent.trim();
  }

  function readInvoice(file, mapping) {
    const row = { name: file.name, raw: new Map(), values: new Map(), amount: null, issues: [] };
    let root;
    try {
      if (file.error) throw new Error(file.error);
      const source = typeof file.source === 'string' ? file.source : decodeXml(file.source);
      if (/<!\s*(?:DOCTYPE|ENTITY)\b/i.test(source)) throw new Error('DOCTYPEやENTITY宣言を含むXMLは取り込めません。');
      const document = new DOMParser().parseFromString(source, 'application/xml');
      root = document.documentElement;
      if (!root || document.getElementsByTagNameNS('*', 'parsererror').length) {
        throw new Error('XMLの構文を確認してください。');
      }
    } catch (error) {
      row.issues.push(error.message);
      return row;
    }

    for (const item of mapping) {
      try {
        const { field } = item;
        const input = readValue(root, item);
        row.raw.set(field, input);
        if (!input && (requiredFields.includes(field) || field === '通貨')) {
          throw new Error(`${field}の値が見つかりません（${item.path}）。`);
        }
        let output = input;
        if (field === '請求額' || (field === '消費税額' && input)) {
          const amount = readYen(input);
          if (amount === null) throw new Error(`${field}は0以上の整数（12桁以内）で指定してください。`);
          if (field === '請求額') row.amount = amount;
          output = amount.toString();
        } else if (field === '請求日') {
          output = readIsoDate(input);
          if (!output) throw new Error('請求日に有効な日付を指定してください。');
        } else if (field === '通貨') {
          output = input.toUpperCase();
          if (output !== 'JPY') throw new Error('通貨はJPYを指定してください。');
        }
        if (spreadsheetText(output) !== output) throw new Error(`${field}の先頭文字を確認してください。`);
        row.values.set(field, output);
      } catch (error) {
        row.issues.push(error.message);
      }
    }
    return row;
  }

  function calculate(files, mappingSource) {
    const mapping = readMapping(mappingSource);
    if (!files.length) throw new Error('仕入先XMLを選択してください。');
    const rows = files.map(file => readInvoice(file, mapping));
    const invoiceKeys = new Map();
    for (const row of rows) {
      const supplier = row.values.get('仕入先コード');
      const invoice = row.values.get('請求番号');
      if (!supplier || !invoice) continue;
      const key = JSON.stringify([supplier, invoice]);
      if (!invoiceKeys.has(key)) invoiceKeys.set(key, []);
      invoiceKeys.get(key).push(row);
    }
    for (const duplicates of invoiceKeys.values()) {
      if (duplicates.length < 2) continue;
      for (const row of duplicates) row.issues.push(`同じ仕入先コード・請求番号が${duplicates.length}件あります。`);
    }

    const clean = rows.filter(row => !row.issues.length);
    const output = clean.map(row => mapping.map(item => row.values.get(item.field)));
    const amountIndex = mapping.findIndex(item => item.field === '請求額');
    const sourceTotal = rows.reduce((total, row) => total + (row.amount ?? 0n), 0n);
    const outputTotal = output.reduce((total, cells) => total + BigInt(cells[amountIndex]), 0n);
    const errorCount = rows.length - clean.length;
    const complete = errorCount === 0 && sourceTotal === outputTotal;
    return { rows, mapping, output, sourceTotal, outputTotal, errorCount, complete };
  }

  function importCsv(result) {
    if (!result.complete) throw new Error('全ファイルの確認が完了してから会計取込CSVを保存してください。');
    return writeCsv([result.mapping.map(item => item.column), ...result.output]);
  }

  function reportCsv(result) {
    const amountIndex = result.mapping.findIndex(item => item.field === '請求額');
    const totals = [result.sourceTotal, result.outputTotal].map(total => result.mapping.map((_, index) => index === amountIndex ? total : ''));
    return writeCsv([
      ['XMLファイル', '結果', ...result.mapping.map(item => item.field), '確認事項'],
      ...result.rows.map(row => [spreadsheetText(row.name), row.issues.length ? '要確認' : '変換可能',
        ...result.mapping.map(item => spreadsheetText(row.raw.get(item.field) ?? '')), row.issues.join(' ')]),
      ['', '入力から読み取れた請求額合計', ...totals[0], ''],
      ['', '変換できた請求額合計', ...totals[1], result.complete ? '' : '会計取込CSVは未確定です。'],
    ]);
  }

  return { calculate, importCsv, reportCsv, defaultMapping };
})();
