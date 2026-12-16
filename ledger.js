'use strict';

const ledgerCalculator = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, readIsoDate, spreadsheetText, writeCsv } = shared;

  const receivableOrder = ['期限超過', '期限当日', '期限前', '入金済み'];
  const paymentMethods = new Map([
    ['現金', '現金'],
    ['銀行振込', '銀行振込'], ['振込', '銀行振込'],
    ['クレジットカード', 'クレジットカード'], ['カード', 'クレジットカード'], ['クレカ', 'クレジットカード'],
    ['口座振替', '口座振替'], ['引き落とし', '口座振替'],
    ['電子マネー', '電子マネー'],
    ['QRコード決済', 'QRコード決済'], ['QR決済', 'QRコード決済'],
    ['小切手', '小切手'],
  ]);
  const paymentOrder = [...new Set(paymentMethods.values()), '未分類'];

  function checkAmount(row, column, issues) {
    const amount = readYen(row.get(column));
    if (amount === null) issues.push(`${column}を0以上の整数（12桁以内）で入力してください。`);
    return amount;
  }

  function receivable(row, cutoff, issues) {
    const due = readIsoDate(row.get('支払期限'));
    const billed = checkAmount(row, '請求額', issues);
    const received = checkAmount(row, '入金額', issues);
    if (!due) issues.push('支払期限に有効な日付を入力してください。');
    if (billed !== null && received !== null && received > billed) {
      issues.push('入金額が請求額を超えています。');
    }
    if (issues.length) return { group: '入力不備', amount: null };

    const amount = billed - received;
    let group = '入金済み';
    if (amount > 0n) {
      if (due < cutoff) group = '期限超過';
      else if (due === cutoff) group = '期限当日';
      else group = '期限前';
    }
    return { group, amount };
  }

  function expense(row, month, issues) {
    const date = readIsoDate(row.get('経費日'));
    if (date && !date.startsWith(`${month}-`) && !issues.length) return { group: '対象月外', amount: null };
    const department = row.get('部署');
    const amount = checkAmount(row, '金額', issues);
    if (!date) issues.push('経費日に有効な日付を入力してください。');
    if (!department) issues.push('部署を入力してください。');
    return issues.length ? { group: '入力不備', amount: null } : { group: department, amount };
  }

  function settlement(row, _, issues) {
    const amount = checkAmount(row, '金額', issues);
    const input = row.get('支払方法').normalize('NFKC').toUpperCase();
    const method = paymentMethods.get(input);
    const invalidAmountOrWidth = issues.length > 0;
    if (!method) issues.push('支払方法を分類できません。');
    if (invalidAmountOrWidth) return { group: '入力不備', amount: null };
    return { group: method ?? '未分類', amount };
  }

  const workflows = {
    B33: {
      title: '期限超過の売掛金集計', fileLabel: '売掛明細',
      required: ['支払期限', '請求額', '入金額'], optional: ['請求書番号'],
      criterionLabel: '基準日', criterionType: 'date', criterionHelp: '基準日より前に期限を迎えた未入金残高を集計します。',
      totalLabel: '未入金残高', primaryGroup: '期限超過', primaryLabel: '期限超過額',
      groupLabel: '期限区分', order: receivableOrder, inspect: receivable,
    },
    B36: {
      title: '部署別経費の月次集計', fileLabel: '経費明細',
      required: ['経費日', '部署', '金額'], optional: ['明細番号'],
      criterionLabel: '対象月', criterionType: 'month', criterionHelp: '経費日が対象月に含まれる明細を集計します。',
      totalLabel: '対象月の経費合計', groupLabel: '部署', inspect: expense,
    },
    B40: {
      title: '支払方法別の精算明細作成', fileLabel: '精算明細',
      required: ['支払方法', '金額'], optional: ['明細番号'],
      totalLabel: '精算合計', groupLabel: '支払方法', order: paymentOrder, inspect: settlement,
    },
  };

  function calculate(code, source, criterion = '') {
    if (!Object.hasOwn(workflows, code)) throw new Error('業務を選択してください。');
    const workflow = workflows[code];
    if (workflow.criterionType === 'date') {
      criterion = readIsoDate(criterion);
      if (!criterion) throw new Error('基準日に有効な日付を指定してください。');
    }
    if (workflow.criterionType === 'month' && !/^(?!0000)\d{4}-(?:0[1-9]|1[0-2])$/.test(criterion)) {
      throw new Error('対象月を指定してください。');
    }
    if (!workflow.criterionType) criterion = '';

    const { records, hasColumn } = readTable(source, workflow.fileLabel, workflow.required);
    const columns = [...workflow.optional.filter(hasColumn), ...workflow.required];
    const groups = new Map();
    const rows = records.map(row => {
      const issues = [];
      if (!row.validWidth) issues.push('見出しと列数が一致しません。');
      const { group, amount } = workflow.inspect(row, criterion, issues);
      if (amount !== null) {
        const tally = groups.get(group) ?? { name: group, count: 0, amount: 0n };
        tally.count += 1;
        tally.amount += amount;
        groups.set(group, tally);
      }
      return { line: row.line, group, amount, issues, inputs: columns.map(row.get) };
    });

    const summary = workflow.order
      ? workflow.order.filter(name => groups.has(name)).map(name => groups.get(name))
      : [...groups.values()].sort((a, b) => a.name.localeCompare(b.name, 'ja'));
    const total = summary.reduce((total, group) => ({
      count: total.count + group.count,
      amount: total.amount + group.amount,
    }), { count: 0, amount: 0n });
    const errors = rows.filter(row => row.issues.length);
    const excluded = rows.filter(row => row.amount === null && !row.issues.length);
    const invalidCount = errors.filter(row => row.amount === null).length;
    return { code, criterion, columns, rows, summary, total, errors, excluded, invalidCount };
  }

  function resultCsv(result) {
    const workflow = workflows[result.code];
    const { criterion, columns } = result;
    const rows = [[
      '区分', 'CSV行', workflow.criterionLabel ?? '集計条件', workflow.groupLabel,
      '件数', '集計額(円)', ...columns.map(name => `入力${name}`), '確認事項',
    ]];
    const empty = columns.map(() => '');
    for (const group of result.summary) {
      rows.push(['集計', '', criterion, spreadsheetText(group.name), group.count, group.amount, ...empty, '']);
    }
    const totalNote = result.invalidCount ? `${result.invalidCount} 行を集計から除外しています。` : '';
    rows.push([workflow.totalLabel, '', criterion, '', result.total.count, result.total.amount, ...empty, totalNote]);
    const detailOrder = [...paymentOrder, '入力不備'];
    const details = result.code === 'B40'
      ? [...result.rows].sort((a, b) => detailOrder.indexOf(a.group) - detailOrder.indexOf(b.group))
      : result.rows;
    for (const row of details) {
      rows.push([
        '明細', row.line, criterion, spreadsheetText(row.group), '', row.amount,
        ...row.inputs.map(spreadsheetText), row.issues.join(' '),
      ]);
    }
    return writeCsv(rows);
  }

  return { workflows, calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = ledgerCalculator;
