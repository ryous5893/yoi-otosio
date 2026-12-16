'use strict';

const quoteCalculator = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, decimalText, roundAmount, roundingLabel, spreadsheetText, writeCsv } = shared;
  const scale = 1_000_000n;
  const denominator = scale ** 3n * 100n;
  const denominatorDigits = denominator.toString().length - 1;
  function readDecimal(value) {
    if (!/^\d{1,12}(?:\.\d{1,6})?$/.test(value)) return null;
    const [whole, fractional = ''] = value.split('.');
    return BigInt(whole) * scale + BigInt(fractional.padEnd(6, '0'));
  }

  function readPrices(text) {
    const { records } = readTable(text, '価格表', ['品目コード', '品目名', '単価']);
    const prices = new Map();
    const errors = [];

    for (const row of records) {
      const code = row.get('品目コード');
      const name = row.get('品目名');
      const unitPrice = readDecimal(row.get('単価'));
      const issues = [];

      if (!row.validWidth) issues.push('見出しと列数が一致しません。');
      if (!code) issues.push('品目コードを入力してください。');
      if (!name) issues.push('品目名を入力してください。');
      if (unitPrice === null) issues.push('単価を0以上の数値で入力してください。');
      if (prices.has(code)) {
        const previous = prices.get(code);
        issues.push(`品目コード「${code}」が${previous.line}行目と重複しています。`);
        previous.valid = false;
      } else if (code) {
        prices.set(code, { name, unitPrice, line: row.line, valid: !issues.length });
      }

      if (issues.length) errors.push({ line: row.line, message: issues.join(' ') });
    }
    return { prices, errors };
  }

  function calculateLine(input, prices, rounding) {
    const code = input.get('品目コード');
    const quantityInput = input.get('数量');
    const rateInput = input.get('値引率(%)');
    const discountInput = input.get('値引額');
    const price = prices.get(code);
    const quantity = readDecimal(quantityInput);
    const rate = rateInput ? readDecimal(rateInput) : 0n;
    const fixedDiscount = discountInput ? readDecimal(discountInput) : 0n;
    const issues = [];

    if (!input.validWidth) issues.push('見出しと列数が一致しません。');
    if (!code) issues.push('品目コードを入力してください。');
    else if (!price) issues.push('価格表に未登録の品目です。');
    else if (!price.valid) issues.push(`価格表 ${price.line}行目の品目に不備があります。`);
    if (quantity === null || quantity === 0n) issues.push('数量を0より大きい数値で入力してください。');
    if (rate === null || rate > 100n * scale) issues.push('値引率を0～100の数値で入力してください。');
    if (fixedDiscount === null) issues.push('値引額を0以上の数値で入力してください。');
    if (rateInput && discountInput) issues.push('値引率と値引額は片方だけ入力してください。');

    const line = {
      line: input.line, code, quantityInput, rateInput, discountInput,
      name: price?.valid ? price.name : '',
      unitPrice: price?.valid ? decimalText(price.unitPrice) : '',
      priceLine: price?.line ?? null,
      discount: '',
      beforeRounding: '',
      amount: null,
      issues,
    };
    if (issues.length) return line;

    const gross = price.unitPrice * quantity * scale * 100n;
    const discount = rateInput ? price.unitPrice * quantity * rate : fixedDiscount * (denominator / scale);
    if (discount > gross) {
      issues.push('値引額が値引前の行金額を超えています。');
      return line;
    }

    const net = gross - discount;
    line.discount = decimalText(discount, denominatorDigits);
    line.beforeRounding = decimalText(net, denominatorDigits);
    line.amount = roundAmount(net, denominator, rounding);
    return line;
  }

  function calculate(priceSource, lineSource, rounding) {
    const label = roundingLabel(rounding);
    const { prices, errors: priceErrors } = readPrices(priceSource);
    const { records: entries } = readTable(lineSource, '見積明細', ['品目コード', '数量']);
    const lines = entries.map(row => calculateLine(row, prices, rounding));
    const validLines = lines.filter(row => row.amount !== null);
    const subtotal = validLines.reduce((sum, row) => sum + row.amount, 0n);
    const complete = validLines.length === lines.length && priceErrors.length === 0;

    return {
      lines, priceErrors, subtotal, complete,
      total: complete ? subtotal : null,
      validCount: validLines.length,
      rounding: label,
    };
  }

  function resultCsv(result) {
    const rows = [[
      '区分', 'CSV行', '品目コード', '品目名', '数量', '価格表のCSV行', '適用単価(円)',
      '入力値引率(%)', '入力値引額(円)', '適用値引額(円)', '端数処理前(円)', '端数処理', '金額(円)', '確認事項',
    ]];
    for (const row of result.lines) {
      rows.push([
        '明細', row.line, spreadsheetText(row.code), spreadsheetText(row.name), spreadsheetText(row.quantityInput),
        row.priceLine, row.unitPrice, spreadsheetText(row.rateInput), spreadsheetText(row.discountInput),
        row.discount, row.beforeRounding, result.rounding, row.amount, row.issues.join(' '),
      ]);
    }
    for (const error of result.priceErrors) {
      rows.push(['価格表の不備', error.line, '', '', '', '', '', '', '', '', '', '', '', error.message]);
    }
    rows.push([
      result.complete ? '見積合計(税抜)' : '計算済み分の小計(税抜)',
      '', '', '', '', '', '', '', '', '', '', result.rounding, result.subtotal,
      result.complete ? '' : '不備を修正するまで見積合計は確定できません。',
    ]);
    return writeCsv(rows);
  }

  return { calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = quoteCalculator;
