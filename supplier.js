'use strict';

const supplierPayments = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, readIsoDate, spreadsheetText, writeCsv } = shared;
  const paymentMonths = new Map([['当月', 0], ['翌月', 1], ['翌々月', 2]]);
  const adjustments = new Map([['調整なし', 0], ['翌営業日', 1], ['前営業日', -1]]);

  function readDay(value) {
    if (value === '月末') return 31;
    return /^(?:0?[1-9]|[12][0-9]|3[01])$/.test(value) ? Number(value) : null;
  }

  function readTerms(source) {
    const columns = ['仕入先コード', '締日', '支払月', '支払日', '休日調整'];
    const { records } = readTable(source, '支払条件表', columns);
    const terms = new Map();
    const rows = records.map(row => {
      const [code, closeInput, monthInput, payInput, adjustment] = columns.map(row.get);
      const closingDay = readDay(closeInput);
      const paymentDay = readDay(payInput);
      const monthOffset = paymentMonths.get(monthInput);
      const direction = adjustments.get(adjustment);
      const issues = [];
      if (!row.validWidth) issues.push('見出しと列数が一致しません。');
      if (!code) issues.push('仕入先コードを入力してください。');
      if (closingDay === null) issues.push('締日は1～31または月末を指定してください。');
      if (monthOffset === undefined) issues.push('支払月は当月・翌月・翌々月から指定してください。');
      if (paymentDay === null) issues.push('支払日は1～31または月末を指定してください。');
      if (direction === undefined) issues.push('休日調整は翌営業日・前営業日・調整なしから指定してください。');
      const term = { line: row.line, code, closingDay, paymentDay, monthOffset, direction, adjustment, issues,
        label: `${closeInput === '月末' ? '月末' : `${closeInput}日`}締め・${monthInput}${payInput === '月末' ? '末' : `${payInput}日`}・${adjustment}` };
      if (code) {
        const previous = terms.get(code);
        if (previous) {
          if (!previous.duplicate) previous.issues.push('仕入先コードが重複しています。');
          previous.duplicate = true;
          issues.push(`仕入先コードが${previous.line}行目と重複しています。`);
        } else {
          terms.set(code, term);
        }
      }
      return term;
    });
    return { terms, errors: rows.filter(row => row.issues.length) };
  }

  function readHolidays(source) {
    if (source === null) return new Set();
    const { records } = readTable(source, '休日一覧', ['日付'], { allowEmpty: true });
    const dates = new Set();
    const invalid = [];
    for (const row of records) {
      const date = readIsoDate(row.get('日付'));
      if (!row.validWidth || !date) invalid.push(row.line);
      else dates.add(date);
    }
    if (invalid.length) throw new Error(`休日一覧 ${invalid.join('、')}行の日付または列数を確認してください。`);
    return dates;
  }

  function monthDay(isoDate, offset, day) {
    const first = new Date(`${isoDate.slice(0, 7)}-01T00:00:00Z`);
    first.setUTCMonth(first.getUTCMonth() + offset);
    const last = new Date(first);
    last.setUTCMonth(last.getUTCMonth() + 1, 0);
    first.setUTCDate(Math.min(day, last.getUTCDate()));
    return first;
  }

  function inRange(date) {
    return date.getUTCFullYear() >= 1 && date.getUTCFullYear() <= 9999;
  }

  function isoDay(date) {
    return inRange(date) ? date.toISOString().slice(0, 10) : '';
  }

  function adjustDate(on, direction, holidays) {
    const date = new Date(on);
    while (direction && inRange(date)
      && (date.getUTCDay() === 0 || date.getUTCDay() === 6 || holidays.has(isoDay(date)))) {
      date.setUTCDate(date.getUTCDate() + direction);
    }
    return date;
  }

  function schedule(row, terms, holidays) {
    const code = row.get('仕入先コード');
    const invoiceNumber = row.get('仕入番号');
    const purchaseDate = readIsoDate(row.get('仕入日'));
    const amount = readYen(row.get('仕入額'));
    const term = terms.get(code);
    const issues = [];
    if (!row.validWidth) issues.push('見出しと列数が一致しません。');
    if (!code) issues.push('仕入先コードを入力してください。');
    else if (!term) issues.push('支払条件表に仕入先が未登録です。');
    else if (term.issues.length) issues.push(`支払条件表 ${term.line}行目を確認してください。`);
    if (!purchaseDate) issues.push('仕入日に有効な日付を入力してください。');
    if (amount === null) issues.push('仕入額を0以上の整数（12桁以内）で入力してください。');
    const result = { line: row.line, code, invoiceNumber, purchaseDate: purchaseDate || row.get('仕入日'),
      amount, amountInput: row.get('仕入額'), termLine: term?.line, rule: term?.issues.length ? '' : (term?.label ?? ''),
      closing: '', beforeAdjustment: '', payment: '', issues };
    if (issues.length) return result;

    const current = monthDay(purchaseDate, 0, term.closingDay);
    const closing = purchaseDate <= isoDay(current) ? current : monthDay(purchaseDate, 1, term.closingDay);
    result.closing = isoDay(closing);
    if (!result.closing) {
      issues.push('締め日が計算できる日付の範囲を超えています。');
      return result;
    }

    const before = monthDay(result.closing, term.monthOffset, term.paymentDay);
    const adjusted = adjustDate(before, term.direction, holidays);
    result.beforeAdjustment = isoDay(before);
    if (!result.beforeAdjustment || !isoDay(adjusted)) issues.push('支払予定日が計算できる日付の範囲を超えています。');
    else if (before < closing || adjusted < closing) issues.push('調整前または調整後の支払予定日が締め日より前です。');
    else result.payment = isoDay(adjusted);
    return result;
  }

  function calculate(purchaseSource, termSource, holidaySource = null) {
    const { terms, errors: termErrors } = readTerms(termSource);
    const holidays = readHolidays(holidaySource);
    const { records } = readTable(purchaseSource, '仕入明細', ['仕入先コード', '仕入日', '仕入額']);
    const rows = records.map(row => schedule(row, terms, holidays));
    const scheduled = rows.filter(row => row.payment);
    return { rows, termErrors, holidayCount: holidays.size, scheduledCount: scheduled.length,
      total: scheduled.reduce((sum, row) => sum + row.amount, 0n) };
  }

  function resultCsv(result) {
    return writeCsv([[
      '区分', '仕入CSV行', '条件CSV行', '仕入番号', '仕入先コード', '仕入日', '仕入額(円)', '適用条件',
      '締め日', '休日調整前', '支払予定日', '確認事項',
    ], ...result.rows.map(row => [
      row.payment ? '予定あり' : '確認要', row.line, row.termLine, spreadsheetText(row.invoiceNumber),
      spreadsheetText(row.code), spreadsheetText(row.purchaseDate), row.amount ?? spreadsheetText(row.amountInput),
      row.rule, row.closing, row.beforeAdjustment, row.payment, row.issues.join(' '),
    ]), ...result.termErrors.map(row => [
      '支払条件の不備', '', row.line, '', spreadsheetText(row.code), '', '', '', '', '', '', row.issues.join(' '),
    ])]);
  }

  return { calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = supplierPayments;
