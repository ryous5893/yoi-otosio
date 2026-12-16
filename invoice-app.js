'use strict';

(() => {
  const element = id => document.getElementById(id);
  const fileInput = element('invoice-file');
  const rounding = element('rounding');
  const status = element('status');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const invoiceTables = element('invoice-tables');
  const invoiceErrors = element('invoice-errors');
  const totalLabel = element('total-label');
  const totalAmount = element('total-amount');
  const rowCount = element('row-count');
  const sampleName = 'サンプル請求明細.csv';
  let usingSample = false;
  let result = null;
  let inputVersion = 0;

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function canCalculate() {
    return usingSample || fileInput.files.length > 0;
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    saveButton.textContent = 'CSVを保存';
    totalLabel.textContent = '請求合計（税込）';
    totalAmount.textContent = '—';
    rowCount.hidden = true;
    invoiceTables.hidden = true;
    invoiceErrors.hidden = true;
  }

  function updateInputs() {
    inputVersion += 1;
    clearResult();
    element('invoice-name').textContent = usingSample ? sampleName : (fileInput.files[0]?.name ?? 'CSVファイルを選択');
    calculateButton.disabled = !canCalculate();
    showStatus(canCalculate()
      ? '「請求額を計算」を押すと、税率別の内訳と請求合計を確認できます。'
      : '請求明細を選択し、「請求額を計算」を押してください。');
  }

  function renderErrors(calculation) {
    const fragment = document.createDocumentFragment();
    for (const error of calculation.errors) {
      const row = document.createElement('tr');
      row.className = 'invalid-row';
      createCell(row, error.line, 'line-number');
      createCell(row, error.invoiceNumber || '—');
      createCell(row, error.name || '—');
      createCell(row, error.rateInput || '—');
      createCell(row, error.amountInput || '—', 'numeric');
      createCell(row, error.issues.join(' '), 'issue issue-cell');
      fragment.append(row);
    }
    element('error-rows').replaceChildren(fragment);
    invoiceErrors.hidden = false;
    rowCount.textContent = `${calculation.lines.length} 行を読み込み`;
    totalLabel.textContent = '請求合計（未確定）';
    saveButton.textContent = '不備CSVを保存';
    showStatus(`請求明細 ${calculation.errors.length} 行に不備があります。該当行を修正して、再計算してください。`, 'warning');
  }

  function renderTotals(calculation) {
    const taxes = document.createDocumentFragment();
    const invoices = document.createDocumentFragment();
    for (const invoice of calculation.invoices) {
      const number = invoice.invoiceNumber || '番号なし';
      for (const group of invoice.groups) {
        const row = document.createElement('tr');
        createCell(row, number);
        createCell(row, group.category);
        createCell(row, group.count, 'numeric');
        createCell(row, group.taxableBase === null ? '—' : yen(group.taxableBase), 'numeric');
        createCell(row, group.taxBeforeRounding ? yen(group.taxBeforeRounding) : '—', 'numeric');
        createCell(row, yen(group.tax), 'numeric');
        createCell(row, yen(group.amount), 'numeric line-amount');
        taxes.append(row);
      }
      const row = document.createElement('tr');
      createCell(row, number);
      createCell(row, yen(invoice.net), 'numeric');
      createCell(row, yen(invoice.tax), 'numeric');
      createCell(row, yen(invoice.amount), 'numeric line-amount');
      invoices.append(row);
    }
    element('tax-rows').replaceChildren(taxes);
    element('invoice-rows').replaceChildren(invoices);
    invoiceTables.hidden = false;
    totalAmount.textContent = yen(calculation.total.amount);
    rowCount.textContent = `請求書 ${calculation.invoices.length} 件 · 明細 ${calculation.lines.length} 行`;
    showStatus(`${usingSample ? 'サンプル明細の' : ''}計算が完了しました。税額の端数処理は${calculation.rounding}です。`, 'success');
  }

  async function calculate() {
    if (!canCalculate()) return;
    const version = ++inputVersion;
    clearResult();
    calculateButton.disabled = true;
    showStatus('請求明細を読み込んでいます。');

    try {
      const source = usingSample ? invoiceSample : await readFile(fileInput.files[0], '請求明細');
      if (version !== inputVersion) return;
      const calculation = invoiceCalculator.calculate(source, rounding.value);
      if (calculation.total) renderTotals(calculation);
      else renderErrors(calculation);
      rowCount.hidden = false;
      saveButton.disabled = false;
      result = calculation;
    } catch (error) {
      if (version === inputVersion) {
        clearResult();
        showStatus(error.message, 'error');
      }
    } finally {
      if (version === inputVersion) calculateButton.disabled = !canCalculate();
    }
  }

  fileInput.addEventListener('change', () => {
    usingSample = false;
    updateInputs();
  });
  rounding.addEventListener('change', updateInputs);
  element('invoice-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    usingSample = true;
    fileInput.value = '';
    updateInputs();
    calculate();
  });
  element('download-sample').addEventListener('click', () => downloadCsv(`\uFEFF${invoiceSample}`, sampleName));
  saveButton.addEventListener('click', () => {
    if (result) downloadCsv(invoiceCalculator.resultCsv(result), result.total ? '請求金額計算.csv' : '請求金額計算_要確認.csv');
  });
})();
