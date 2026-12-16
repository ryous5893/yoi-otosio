'use strict';

const reconciliation = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, spreadsheetText, writeCsv } = shared;
  const workflows = {
    B32: {
      title: '請求と入金の消込', rightLabel: '入金明細', rightAmount: '入金額', rightId: '入金番号',
      rightHelp: '必須列は入金額です。請求書番号・取引先コード・入金番号も指定できます。',
    },
    B38: {
      title: '請求書と会計登録額の突合', rightLabel: '会計登録一覧', rightAmount: '会計登録額', rightId: '伝票番号',
      rightHelp: '必須列は請求書番号と会計登録額です。伝票番号も指定できます。',
    },
  };

  function readEntries(source, { label, amountColumn, idColumn, invoiceRequired, positive }) {
    const required = invoiceRequired ? ['請求書番号', amountColumn] : [amountColumn];
    const { records } = readTable(source, label, required, { allowEmpty: true });
    return records.map(row => {
      const invoiceNumber = row.get('請求書番号');
      const reference = idColumn ? row.get(idColumn) : '';
      const partner = row.get('取引先コード');
      const amountInput = row.get(amountColumn);
      const amount = readYen(amountInput);
      const issues = [];
      if (!row.validWidth) issues.push('見出しと列数が一致しません。');
      if (invoiceRequired && !invoiceNumber) issues.push('請求書番号を入力してください。');
      if (amount === null || (positive && amount === 0n)) {
        const range = positive ? '1以上' : '0以上';
        issues.push(`${amountColumn}「${amountInput}」は${range}の整数（12桁以内）で入力してください。`);
      }
      return { line: row.line, invoiceNumber, reference, partner, amount, issues };
    });
  }

  function groupEntries(entries, field, label) {
    const groups = new Map();
    for (const entry of entries) {
      const key = entry[field];
      if (!key) continue;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(entry);
    }
    for (const entries of groups.values()) {
      if (entries.length === 1) continue;
      for (const entry of entries) entry.issues.push(`${label}が重複しています（同じ番号が${entries.length}件）。`);
    }
    return groups;
  }

  function sourceIssues(entries, label) {
    return entries.filter(entry => entry.issues.length).map(entry => `${label} ${entry.line}行: ${entry.issues.join(' ')}`);
  }

  function makeRow({ type, status, invoiceNumber, left = [], right = [], billed = null, registered = null,
    difference = null, note = '', review = true, matched = false }) {
    return {
      type, status, invoiceNumber,
      leftLines: left.map(entry => entry.line).join('、'),
      rightLines: right.map(entry => entry.line).join('、'),
      references: right.map(entry => entry.reference).filter(Boolean).join('、'),
      partners: [...new Set([...left, ...right].map(entry => entry.partner).filter(Boolean))].join('、'),
      billed, registered, difference, note, review, matched,
    };
  }

  function accountingRows(invoices, invoiceGroups, accounts) {
    const rows = [];
    const accountGroups = groupEntries(accounts, 'invoiceNumber', '請求書番号');
    const numbers = new Set([...invoiceGroups.keys(), ...accountGroups.keys()]);
    for (const invoiceNumber of numbers) {
      const left = invoiceGroups.get(invoiceNumber) ?? [];
      const right = accountGroups.get(invoiceNumber) ?? [];
      const issues = [...sourceIssues(left, '請求'), ...sourceIssues(right, '会計')];
      const billed = left.length === 1 ? left[0].amount : null;
      const registered = right.length === 1 ? right[0].amount : null;
      const row = { type: '請求・会計', invoiceNumber, left, right, billed, registered };

      if (issues.length) rows.push(makeRow({ ...row, status: '照合不可', note: issues.join(' ') }));
      else if (!right.length) rows.push(makeRow({ ...row, status: '会計未登録', note: '会計登録一覧に同じ請求書番号がありません。' }));
      else if (!left.length) rows.push(makeRow({ ...row, status: '会計のみ', note: '請求一覧に同じ請求書番号がありません。' }));
      else {
        const difference = registered - billed;
        const matched = difference === 0n;
        rows.push(makeRow({ ...row, status: matched ? '一致' : '差額あり', difference, matched, review: !matched }));
      }
    }
    for (const invoice of invoices.filter(entry => !entry.invoiceNumber)) {
      rows.push(makeRow({ type: '請求・会計', status: '照合不可', invoiceNumber: '', left: [invoice], billed: invoice.amount,
        note: invoice.issues.join(' ') }));
    }
    for (const account of accounts.filter(entry => !entry.invoiceNumber)) {
      rows.push(makeRow({ type: '請求・会計', status: '照合不可', invoiceNumber: '', right: [account], registered: account.amount,
        note: account.issues.join(' ') }));
    }
    return rows;
  }

  function paymentRows(invoices, invoiceGroups, payments) {
    groupEntries(payments, 'reference', '入金番号');
    const balances = new Map(invoices.filter(invoice => !invoice.issues.length).map(invoice => [invoice.invoiceNumber, {
      invoice, deposits: [], received: 0n, pending: [],
    }]));
    const resultsByPayment = new Map();
    const savePayment = (payment, status, options = {}) => {
      resultsByPayment.set(payment, makeRow({ type: '入金明細', status, invoiceNumber: payment.invoiceNumber,
        right: [payment], registered: payment.amount, ...options }));
    };

    for (const payment of payments) {
      const { invoiceNumber, partner, amount, issues } = payment;
      const balance = balances.get(invoiceNumber);
      if (issues.length) {
        balance?.pending.push(payment.line);
        savePayment(payment, '入金入力不備', { left: balance ? [balance.invoice] : [], note: issues.join(' ') });
      } else if (invoiceNumber) {
        if (balance && partner && balance.invoice.partner && partner !== balance.invoice.partner) {
          balance.pending.push(payment.line);
          savePayment(payment, '取引先不一致', { left: [balance.invoice], note: '請求と入金の取引先コードが異なります。' });
        } else if (balance) {
          balance.deposits.push(payment);
          balance.received += amount;
          savePayment(payment, '請求に紐付け済み', { left: [balance.invoice], review: false });
        } else if (invoiceGroups.has(invoiceNumber)) {
          savePayment(payment, '請求照合不可', { left: invoiceGroups.get(invoiceNumber), note: '請求一覧の同じ番号に入力不備があります。' });
        } else {
          savePayment(payment, '請求未登録', { note: '請求一覧に指定された請求書番号がありません。' });
        }
      }
    }

    const byOutstanding = new Map();
    for (const balance of balances.values()) {
      const remaining = balance.invoice.amount - balance.received;
      if (remaining <= 0n) continue;
      if (!byOutstanding.has(remaining)) byOutstanding.set(remaining, []);
      byOutstanding.get(remaining).push(balance);
    }
    for (const payment of payments.filter(entry => !resultsByPayment.has(entry))) {
      const candidates = (byOutstanding.get(payment.amount) ?? []).filter(balance =>
        !payment.partner || balance.invoice.partner === payment.partner
      );
      if (!candidates.length) {
        savePayment(payment, '候補なし', { note: '入金額と同額の未入金残高を持つ請求が見つかりません。' });
        continue;
      }
      for (const candidate of candidates) candidate.pending.push(payment.line);
      const left = candidates.map(candidate => candidate.invoice);
      const numbers = left.map(invoice => invoice.invoiceNumber).join('、');
      savePayment(payment, candidates.length === 1 ? '候補1件' : '候補複数', {
        left, note: `金額からの候補: ${numbers}。請求書番号を確認してください。`,
      });
    }

    const rows = invoices.map(invoice => {
      const row = { type: '請求別消込', invoiceNumber: invoice.invoiceNumber, left: [invoice], billed: invoice.amount };
      if (invoice.issues.length) return makeRow({ ...row, status: '請求照合不可', note: invoice.issues.join(' ') });
      const { received, deposits, pending } = balances.get(invoice.invoiceNumber);
      const difference = received - invoice.amount;
      const compared = { ...row, right: deposits, registered: received, difference };
      if (pending.length) return makeRow({ ...compared, status: '入金要確認', note: `入金CSV ${pending.join('、')}行を確認してください。` });
      if (difference > 0n) return makeRow({ ...compared, status: '過入金' });
      if (difference < 0n) return makeRow({ ...compared, status: deposits.length ? '入金不足' : '未入金' });
      if (!deposits.length) return makeRow({ ...compared, status: '入金不要', review: false });
      return makeRow({ ...compared, status: deposits.length > 1 ? '分割入金で一致' : '一致', review: false, matched: true });
    });
    return [...rows, ...payments.map(payment => resultsByPayment.get(payment))];
  }

  function calculate(code, leftSource, rightSource) {
    if (!Object.hasOwn(workflows, code)) throw new Error('業務を選択してください。');
    const workflow = workflows[code];
    const invoices = readEntries(leftSource, { label: '請求一覧', amountColumn: '請求額', invoiceRequired: true });
    const right = readEntries(rightSource, {
      label: workflow.rightLabel, amountColumn: workflow.rightAmount, idColumn: workflow.rightId,
      invoiceRequired: code === 'B38', positive: code === 'B32',
    });
    const invoiceGroups = groupEntries(invoices, 'invoiceNumber', '請求書番号');
    const rows = code === 'B32' ? paymentRows(invoices, invoiceGroups, right) : accountingRows(invoices, invoiceGroups, right);
    return { code, rows, invoiceCount: invoices.length, rightCount: right.length,
      matchedCount: rows.filter(row => row.matched).length,
      reviewCount: rows.filter(row => row.review).length };
  }

  function resultCsv(result) {
    const workflow = workflows[result.code];
    return writeCsv([[
      '区分', '結果', '請求書番号', '請求CSV行', `${workflow.rightLabel}CSV行`, workflow.rightId, '取引先コード',
      '請求額(円)', `${workflow.rightAmount}(円)`, `差額(${workflow.rightAmount}-請求額・円)`, '確認事項',
    ], ...result.rows.map(row => [
      row.type, row.status, spreadsheetText(row.invoiceNumber), row.leftLines, row.rightLines,
      spreadsheetText(row.references), spreadsheetText(row.partners), row.billed, row.registered, row.difference, row.note,
    ])]);
  }

  return { workflows, calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = reconciliation;
