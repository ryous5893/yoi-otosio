'use strict';

(() => {
  const element = id => document.getElementById(id);
  const files = { purchases: element('purchases-file'), terms: element('terms-file'), holidays: element('holidays-file') };
  const names = { purchases: '仕入明細', terms: '支払条件表', holidays: '休日一覧' };
  const closeButton = element('clear-holidays');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const status = element('status');
  const filter = element('supplier-filter');
  const total = element('supplier-total');
  const rowBody = element('supplier-rows');
  const conditionErrors = element('term-errors');
  let usingSample = false;
  let result = null;
  let version = 0;

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function canCalculate() {
    return usingSample || (files.purchases.files.length > 0 && files.terms.files.length > 0);
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    total.hidden = true;
    element('supplier-count').textContent = '—';
    element('supplier-results').hidden = true;
    rowBody.replaceChildren();
  }

  function updateInputs() {
    version += 1;
    clearResult();
    for (const [key, input] of Object.entries(files)) {
      element(`${key}-name`).textContent = usingSample ? `サンプル${names[key]}.csv` : (input.files[0]?.name ?? 'CSVファイルを選択');
    }
    closeButton.hidden = usingSample || !files.holidays.files.length;
    calculateButton.disabled = !canCalculate();
    showStatus(canCalculate() ? '「支払予定日を作成」を押してください。' : '仕入明細と支払条件表を選択してください。');
  }

  function detail(cell, text) {
    if (!text) return;
    const span = document.createElement('span');
    span.className = 'cell-detail';
    span.textContent = text;
    cell.append(span);
  }

  function renderRows() {
    if (!result) return;
    const rows = filter.value === 'issues' ? result.rows.filter(row => row.issues.length) : result.rows;
    const fragment = document.createDocumentFragment();
    for (const entry of rows) {
      const row = document.createElement('tr');
      if (entry.issues.length) row.className = 'invalid-row';
      detail(createCell(row, entry.line, 'line-number'), entry.invoiceNumber);
      createCell(row, entry.code || '—');
      createCell(row, entry.purchaseDate || '—');
      createCell(row, entry.amount === null ? (entry.amountInput || '—') : yen(entry.amount), 'numeric');
      createCell(row, entry.closing || '—');
      createCell(row, entry.beforeAdjustment || '—');
      createCell(row, entry.payment || '—', 'line-amount');
      detail(createCell(row, entry.rule || '—'), entry.termLine ? `条件CSV ${entry.termLine}行` : '');
      createCell(row, entry.issues.join(' ') || '—', 'issue-cell');
      fragment.append(row);
    }
    rowBody.replaceChildren(fragment);
  }

  function renderResult(calculation) {
    const pending = calculation.rows.length - calculation.scheduledCount;
    element('supplier-count').textContent = `${calculation.scheduledCount} / ${calculation.rows.length} 件`;
    total.textContent = `予定日のある仕入額 ${yen(calculation.total)}`;
    total.hidden = false;
    const parts = [`土日に加え、休日一覧の ${calculation.holidayCount} 日を参照しました。`];
    if (pending) parts.push(`仕入明細 ${pending} 行は予定日を確定できません。`);
    if (calculation.termErrors.length) parts.push(`支払条件表 ${calculation.termErrors.length} 行に不備があります。`);
    showStatus(parts.join(' '), pending || calculation.termErrors.length ? 'warning' : 'success');
    conditionErrors.hidden = !calculation.termErrors.length;
    conditionErrors.open = Boolean(calculation.termErrors.length);
    element('term-errors-heading').textContent = `支払条件表の不備（${calculation.termErrors.length} 行）`;
    element('term-errors-list').replaceChildren(...calculation.termErrors.map(error => {
      const item = document.createElement('li');
      item.textContent = `${error.line} 行（${error.code || 'コードなし'}） ${error.issues.join(' ')}`;
      return item;
    }));
    filter.value = 'all';
    element('supplier-filter-field').hidden = !pending;
    renderRows();
    element('supplier-results').hidden = false;
    saveButton.disabled = false;
  }

  async function calculate() {
    if (!canCalculate()) return;
    const current = ++version;
    clearResult();
    calculateButton.disabled = true;
    showStatus('CSVを読み込んでいます。');
    try {
      const sources = usingSample ? [supplierSample.purchases, supplierSample.terms, supplierSample.holidays] : await Promise.all([
        readFile(files.purchases.files[0], names.purchases),
        readFile(files.terms.files[0], names.terms),
        files.holidays.files.length ? readFile(files.holidays.files[0], names.holidays) : null,
      ]);
      if (current !== version) return;
      result = supplierPayments.calculate(...sources);
      renderResult(result);
    } catch (error) {
      if (current === version) {
        clearResult();
        showStatus(error.message, 'error');
      }
    } finally {
      if (current === version) calculateButton.disabled = !canCalculate();
    }
  }

  for (const [key, input] of Object.entries(files)) {
    input.addEventListener('change', () => {
      usingSample = false;
      updateInputs();
    });
    element(`${key}-sample`).addEventListener('click', () => downloadCsv(`\uFEFF${supplierSample[key]}`, `サンプル${names[key]}.csv`));
  }
  closeButton.addEventListener('click', () => {
    files.holidays.value = '';
    updateInputs();
  });
  filter.addEventListener('change', renderRows);
  element('supplier-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    usingSample = true;
    for (const input of Object.values(files)) input.value = '';
    updateInputs();
    calculate();
  });
  saveButton.addEventListener('click', () => {
    if (result) downloadCsv(supplierPayments.resultCsv(result), 'B37_仕入先支払予定日.csv');
  });
})();
