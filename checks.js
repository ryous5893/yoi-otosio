'use strict';

const workflowChecks = (() => {
  const shared = typeof module !== 'undefined' ? require('./shared.js') : accounting;
  const { readTable, readYen, readIsoDate, spreadsheetText, writeCsv } = shared;
  const workflows = {
    B34: {
      title: '経費精算の承認対象確認', fileLabel: '経費明細',
      required: ['金額'], optional: ['明細番号', '部署', '費目'],
      help: '必須列は金額です。費目による判定を使う場合は費目も入力してください。',
      primaryLabel: '承認対象', primaryStatus: '承認対象',
    },
    B35: {
      title: '二重請求候補の検出', fileLabel: '仕入請求台帳',
      required: ['仕入先', '請求番号', '請求額'], optional: ['請求日'],
      help: '必須列は仕入先・請求番号・請求額です。請求番号が空欄の明細には請求日を入力してください。',
      primaryLabel: '候補に含まれる明細', primaryStatus: '二重請求候補',
    },
  };

  function prepareEntries(source, workflow) {
    const { records, hasColumn } = readTable(source, workflow.fileLabel, workflow.required);
    const columns = [...workflow.optional.filter(hasColumn), ...workflow.required];
    const rows = records.map(row => ({
      line: row.line,
      inputs: columns.map(row.get),
      get: row.get,
      issues: row.validWidth ? [] : ['見出しと列数が一致しません。'],
    }));
    return { columns, rows };
  }

  function readAmount(row, column) {
    const amount = readYen(row.get(column));
    if (amount === null) row.issues.push(`${column}を0以上の整数（12桁以内）で入力してください。`);
    return amount;
  }

  function approval(source, thresholdInput, categoryInput) {
    const threshold = readYen(thresholdInput.trim());
    if (threshold === null) throw new Error('承認基準額を0以上の整数（12桁以内）で指定してください。');
    const categories = new Set(categoryInput.split(/\r?\n/).map(value => value.trim()).filter(Boolean));
    const { columns, rows } = prepareEntries(source, workflows.B34);
    const decisions = rows.map(row => {
      const amount = readAmount(row, '金額');
      const category = row.get('費目');
      const byAmount = amount !== null && amount >= threshold;
      const byCategory = categories.has(category);
      if (categories.size && !category && !byAmount) {
        row.issues.push('費目を入力すると、費目の承認条件を確認できます。');
      }
      if (row.issues.length) return { ...row, amount, status: '入力要確認', reason: '' };
      const reasons = [];
      if (byAmount) reasons.push('金額が承認基準額以上');
      if (byCategory) reasons.push('常に承認が必要な費目');
      return { ...row, amount, status: reasons.length ? '承認対象' : '対象外',
        reason: reasons.join('、') || (categories.size ? '基準額未満で、指定費目にも該当しません。' : '基準額未満です。') };
    });
    const approved = decisions.filter(row => row.status === '承認対象');
    const amount = approved.reduce((total, row) => total + row.amount, 0n);
    return { columns, rows: decisions, threshold, categories: [...categories], primaryAmount: amount, groups: [] };
  }

  function groupBy(rows, keyOf) {
    const groups = new Map();
    for (const row of rows) {
      const key = JSON.stringify(keyOf(row));
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    return groups.values();
  }

  function compareInvoices(source) {
    const { columns, rows } = prepareEntries(source, workflows.B35);
    const entries = rows.map(row => {
      const supplier = row.get('仕入先');
      const number = row.get('請求番号').normalize('NFKC').trim().toUpperCase();
      const amount = readAmount(row, '請求額');
      if (!supplier) row.issues.push('仕入先を入力してください。');
      const invalid = row.issues.length > 0;
      const dateInput = row.get('請求日');
      const date = readIsoDate(dateInput);
      if (dateInput && !date) row.issues.push('請求日に有効な日付を入力してください。');
      if (!number && !date) row.issues.push('請求番号または有効な請求日を入力してください。');
      return { ...row, supplier, number, amount, date, invalid, groupIds: [] };
    });
    const valid = entries.filter(row => !row.invalid);
    const groups = [];

    function addGroup(status, rows, reason) {
      const id = groups.length + 1;
      groups.push({ id, status, supplier: rows[0].supplier, lines: rows.map(row => row.line), reason });
      for (const row of rows) row.groupIds.push(id);
    }

    const numbered = valid.filter(row => row.number);
    for (const sameNumber of groupBy(numbered, row => [row.supplier, row.number])) {
      if (sameNumber.length < 2) continue;
      const amounts = new Map();
      for (const row of sameNumber) {
        if (!amounts.has(row.amount)) amounts.set(row.amount, []);
        amounts.get(row.amount).push(row);
      }
      for (const sameAmount of amounts.values()) {
        if (sameAmount.length < 2) continue;
        const { number, amount } = sameAmount[0];
        addGroup('同一番号・同額', sameAmount, `請求番号 ${number}、請求額 ${amount} 円が一致します。`);
      }
      if (amounts.size > 1) {
        const amountsText = [...amounts.keys()].join(' 円、');
        addGroup('同一番号・金額差', sameNumber, `請求番号 ${sameNumber[0].number} は同じですが、請求額が ${amountsText} 円と異なります。`);
      }
    }

    const dated = valid.filter(row => row.date);
    for (const sameDateAmount of groupBy(dated, row => [row.supplier, row.date, row.amount.toString()])) {
      if (sameDateAmount.length < 2) continue;
      const numbers = new Set(sameDateAmount.map(row => row.number));
      if (numbers.size === 1 && !numbers.has('')) continue;
      const { date, amount } = sameDateAmount[0];
      addGroup('同日・同額', sameDateAmount, `請求日 ${date} と請求額 ${amount} 円が一致します。番号違いや番号なしの明細を含みます。`);
    }

    const results = entries.map(row => {
      const findings = row.groupIds.map(id => `候補 ${id}（${groups[id - 1].status}）`);
      if (findings.length) return { ...row, status: '二重請求候補', reason: findings.join('、') };
      if (row.issues.length) return { ...row, status: '入力要確認', reason: '' };
      return { ...row, status: '候補なし', reason: '' };
    });
    return { columns, rows: results, groups };
  }

  function calculate(code, source, { threshold = '', categories = '' } = {}) {
    if (!Object.hasOwn(workflows, code)) throw new Error('業務を選択してください。');
    const result = code === 'B34' ? approval(source, threshold, categories) : compareInvoices(source);
    return { code, ...result,
      primaryCount: result.rows.filter(row => row.status === workflows[code].primaryStatus).length,
      invalidCount: result.rows.filter(row => row.issues.length).length,
    };
  }

  function resultCsv(result) {
    const inputHeaders = result.columns.map(name => `入力${name}`);
    if (result.code === 'B34') {
      return writeCsv([[
        'CSV行', '結果', '承認基準額(円)', '常に承認が必要な費目', ...inputHeaders, '判定理由', '入力の確認事項',
      ], ...result.rows.map(row => [
        row.line, row.status, result.threshold, spreadsheetText(result.categories.join('、')),
        ...row.inputs.map(spreadsheetText), row.reason, row.issues.join(' '),
      ])]);
    }

    const emptyInputs = inputHeaders.map(() => '');
    return writeCsv([[
      '区分', 'CSV行', '結果', '候補グループ', '候補の仕入先', '候補のCSV行', ...inputHeaders, '判定理由', '入力の確認事項',
    ], ...result.groups.map(group => [
      '候補', '', group.status, group.id, spreadsheetText(group.supplier), group.lines.join('、'),
      ...emptyInputs, group.reason, '',
    ]), ...result.rows.map(row => [
      '明細', row.line, row.status, row.groupIds.join('、'), '', '', ...row.inputs.map(spreadsheetText), row.reason, row.issues.join(' '),
    ])]);
  }

  return { workflows, calculate, resultCsv };
})();

if (typeof module !== 'undefined') module.exports = workflowChecks;
