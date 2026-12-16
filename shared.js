'use strict';

const accounting = (() => {
  const roundingLabels = new Map([
    ['half-up', '四捨五入'],
    ['floor', '切り捨て'],
    ['ceil', '切り上げ'],
  ]);
  const xmlEncodings = new Map([
    ['utf-8', 'utf-8'], ['utf8', 'utf-8'], ['utf-16', 'utf-16'],
    ['utf-16le', 'utf-16le'], ['utf-16be', 'utf-16be'],
    ['shift_jis', 'shift_jis'], ['shift-jis', 'shift_jis'], ['sjis', 'shift_jis'],
    ['windows-31j', 'shift_jis'], ['cp932', 'shift_jis'],
  ]);

  function decodeXml(buffer) {
    const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    const utf8Bom = bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf;
    let wide = '';
    if ((bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0x3c && bytes[1] === 0)) wide = 'utf-16le';
    if ((bytes[0] === 0xfe && bytes[1] === 0xff) || (bytes[0] === 0 && bytes[1] === 0x3c)) wide = 'utf-16be';
    const prefix = new TextDecoder(wide || 'utf-8').decode(bytes.subarray(0, 1024));
    const declaration = /^<\?xml\s[^?]*\?>/.exec(prefix)?.[0] ?? '';
    const label = /\bencoding\s*=\s*(['"])([^'"]+)\1/i.exec(declaration)?.[2]?.toLowerCase();
    const declared = label ? xmlEncodings.get(label) : '';
    if (label && !declared) throw new Error(`文字コード「${label}」には対応していません。`);
    if ((wide && declared && declared !== wide && declared !== 'utf-16')
      || (!wide && declared.startsWith('utf-16')) || (utf8Bom && declared && declared !== 'utf-8')) {
      throw new Error('XML宣言とファイルの文字コードが一致しません。');
    }
    try {
      return new TextDecoder(wide || declared || 'utf-8', { fatal: true }).decode(bytes);
    } catch {
      throw new Error('XMLを指定の文字コードで読み込めません。');
    }
  }

  function parseCsv(text, label) {
    const records = [];
    let cells = [];
    let field = '';
    let line = 1;
    let startLine = 1;
    let quoted = false;
    let closedQuote = false;

    function finishField() {
      cells.push(field.trim());
      field = '';
      closedQuote = false;
    }

    function finishRecord() {
      finishField();
      if (cells.length !== 1 || cells[0] !== '') {
        records.push({ line: startLine, cells });
      }
      cells = [];
    }

    const source = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n');
    for (let index = 0; index < source.length; index += 1) {
      const char = source[index];
      if (quoted) {
        if (char === '"' && source[index + 1] === '"') {
          field += '"';
          index += 1;
        } else if (char === '"') {
          quoted = false;
          closedQuote = true;
        } else {
          field += char;
        }
      } else if (char === ',') {
        finishField();
      } else if (char === '\n') {
        finishRecord();
        startLine = line + 1;
      } else if (closedQuote || (char === '"' && field !== '')) {
        throw new Error(`${label} ${line}行目の引用符の位置が不正です。`);
      } else if (char === '"') {
        quoted = true;
      } else {
        field += char;
      }
      if (char === '\n') line += 1;
    }
    if (quoted) throw new Error(`${label} ${startLine}行目で引用符が閉じていません。`);
    finishRecord();
    return records;
  }

  function readTable(text, label, required, { allowEmpty = false } = {}) {
    const [header, ...rows] = parseCsv(text, label);
    if (!header) throw new Error(`${label}に見出し行がありません。`);

    const columns = new Map();
    header.cells.forEach((name, index) => {
      if (!name) throw new Error(`${label} ${header.line}行目に空の列名があります。`);
      if (columns.has(name)) throw new Error(`${label}の列「${name}」が重複しています。`);
      columns.set(name, index);
    });
    const missing = required.filter(name => !columns.has(name));
    if (missing.length) throw new Error(`${label}に必須列「${missing.join('」「')}」がありません。`);
    if (!rows.length && !allowEmpty) throw new Error(`${label}にデータ行がありません。`);

    const records = rows.map(row => ({
      line: row.line,
      validWidth: row.cells.length === header.cells.length,
      get: name => row.cells[columns.get(name)] ?? '',
    }));
    return { records, hasColumn: name => columns.has(name) };
  }

  function decimalText(value, digits = 6) {
    const padded = value.toString().padStart(digits + 1, '0');
    const fraction = padded.slice(-digits).replace(/0+$/, '');
    return fraction ? `${padded.slice(0, -digits)}.${fraction}` : padded.slice(0, -digits);
  }

  function readYen(value) {
    if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(value)) return null;
    const digits = value.replaceAll(',', '');
    return digits.length <= 12 ? BigInt(digits) : null;
  }

  function readIsoDate(value) {
    const match = /^(\d{4})([-/])(\d{1,2})\2(\d{1,2})$/.exec(value);
    if (!match || match[1] === '0000') return '';
    const [, year, , month, day] = match;
    const iso = `${year}-${month.padStart(2, '0')}-${day.padStart(2, '0')}`;
    const date = new Date(`${iso}T00:00:00Z`);
    return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === iso ? iso : '';
  }

  function roundAmount(amount, denominator, rounding) {
    const whole = amount / denominator;
    const remainder = amount % denominator;
    if (rounding === 'ceil' && remainder > 0n) return whole + 1n;
    if (rounding === 'half-up' && remainder * 2n >= denominator) return whole + 1n;
    return whole;
  }

  function csvRow(cells) {
    return cells.map(value => `"${String(value ?? '').replace(/"/g, '""')}"`).join(',');
  }

  function spreadsheetText(text) {
    return /^\s*[=+\-@＝＋－＠]/u.test(text) ? `'${text}` : text;
  }

  function roundingLabel(rounding) {
    if (!roundingLabels.has(rounding)) throw new Error('端数処理を選択してください。');
    return roundingLabels.get(rounding);
  }

  function writeCsv(rows) {
    return `\uFEFF${rows.map(csvRow).join('\r\n')}\r\n`;
  }

  return { readTable, readYen, readIsoDate, decimalText, roundAmount, roundingLabel, spreadsheetText, writeCsv, decodeXml };
})();

if (typeof module !== 'undefined') module.exports = accounting;
