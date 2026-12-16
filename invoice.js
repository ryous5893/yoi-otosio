'use strict';

const invoiceCalculator = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, decimalText, roundAmount, roundingLabel, spreadsheetText, writeCsv } = shared;
  const categories = [
    { label: '10%', rate: 10n },
    { label: '8%', rate: 8n },
    { label: '非課税', rate: null },
    { label: '対象外', rate: null },
  ];

  function readLine(row, hasInvoiceNumber) {
    const invoiceNumber = row.get('請求書番号');
    const name = row.get('品目名');
    const rateInput = row.get('税率');
    const amountInput = row.get('税抜金額');
    const normalizedRate = rateInput.normalize('NFKC');
    const rate = /^(8|10)(?:\.0+)?%?$/.exec(normalizedRate);
    const category = categories.find(({ label }) => label === (rate ? `${rate[1]}%` : normalizedRate));
    const net = readYen(amountInput);
    const issues = [];
    if (!row.validWidth) issues.push('見出しと列数が一致しません。');
    if (hasInvoiceNumber && !invoiceNumber) issues.push('請求書番号を入力してください。');
    if (!category) issues.push('税率は10%、8%、非課税、対象外のいずれかを入力してください。');
    if (net === null) issues.push('税抜金額を0以上の整数（12桁以内）で入力してください。');
    return { line: row.line, invoiceNumber, name, rateInput, amountInput, category, net, issues };
  }

  function totalAmounts(entries) {
    return entries.reduce((total, entry) => ({
      net: total.net + entry.net,
      tax: total.tax + entry.tax,
      amount: total.amount + entry.amount,
    }), { net: 0n, tax: 0n, amount: 0n });
  }

  function calculate(source, rounding) {
    const label = roundingLabel(rounding);
    const { records, hasColumn } = readTable(source, '請求明細', ['税抜金額', '税率']);
    const hasInvoiceNumber = hasColumn('請求書番号');
    const lines = records.map(row => readLine(row, hasInvoiceNumber));
    const errors = lines.filter(row => row.issues.length);
    if (errors.length) return { lines, errors, invoices: [], total: null, rounding: label };

    const byInvoice = new Map();
    for (const row of lines) {
      if (!byInvoice.has(row.invoiceNumber)) byInvoice.set(row.invoiceNumber, new Map());
      const totals = byInvoice.get(row.invoiceNumber);
      const tally = totals.get(row.category) ?? { net: 0n, count: 0 };
      tally.net += row.net;
      tally.count += 1;
      totals.set(row.category, tally);
    }

    const invoices = Array.from(byInvoice, ([invoiceNumber, totals]) => {
      const groups = categories.filter(category => totals.has(category)).map(category => {
        const { net, count } = totals.get(category);
        const taxable = category.rate !== null;
        const taxNumerator = net * (category.rate ?? 0n);
        const tax = roundAmount(taxNumerator, 100n, rounding);
        return {
          category: category.label, net, count,
          taxableBase: taxable ? net : null,
          taxBeforeRounding: taxable ? decimalText(taxNumerator, 2) : '',
          tax, amount: net + tax,
        };
      });
      return { invoiceNumber, groups, ...totalAmounts(groups) };
    });

    return { lines, errors, invoices, total: totalAmounts(invoices), rounding: label };
  }

  function resultCsv(result) {
    const rows = [[
      '区分', 'CSV行', '請求書番号', '品目名', '税率・区分', '明細数', '入力税抜金額(円)', '入力税率',
      '税抜金額(円)', '課税対象額(円)', '端数処理前の税額(円)', '端数処理', '消費税額(円)', '請求額(円)', '確認事項',
    ]];
    for (const invoice of result.invoices) {
      const number = spreadsheetText(invoice.invoiceNumber);
      for (const group of invoice.groups) {
        rows.push([
          '税率別集計', '', number, '', group.category, group.count, '', '', group.net, group.taxableBase,
          group.taxBeforeRounding, group.taxableBase === null ? '' : result.rounding, group.tax, group.amount, '',
        ]);
      }
      rows.push(['請求書合計', '', number, '', '', '', '', '', invoice.net, '', '', '', invoice.tax, invoice.amount, '']);
    }
    if (result.total) {
      const { net, tax, amount } = result.total;
      rows.push(['全体合計', '', '', '', '', result.lines.length, '', '', net, '', '', '', tax, amount, '']);
    }
    for (const row of result.total ? result.lines : result.errors) {
      rows.push([
        result.total ? '入力明細' : '入力不備', row.line, spreadsheetText(row.invoiceNumber), spreadsheetText(row.name),
        row.category?.label, '', spreadsheetText(row.amountInput), spreadsheetText(row.rateInput), '', '', '', '', '', '',
        row.issues.join(' '),
      ]);
    }
    return writeCsv(rows);
  }

  return { calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = invoiceCalculator;
