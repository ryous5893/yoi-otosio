'use strict';

const element = id => document.getElementById(id);
const form = element('quote-form');
const priceFile = element('price-file');
const quoteFile = element('quote-file');
const rounding = element('rounding');
const calculateButton = element('calculate');
const saveButton = element('save-result');
const status = element('status');
const priceErrors = element('price-errors');
const rowCount = element('row-count');
const resultRows = element('result-rows');
let usingSample = false;
let result = null;
let inputVersion = 0;

function showStatus(message, kind = '') {
  status.textContent = message;
  status.dataset.kind = kind;
}

function canCalculate() {
  return usingSample || (priceFile.files.length > 0 && quoteFile.files.length > 0);
}

function updateFileNames() {
  element('price-name').textContent = usingSample ? 'サンプル価格表.csv' : (priceFile.files[0]?.name ?? 'CSVファイルを選択');
  element('quote-name').textContent = usingSample ? 'サンプル見積明細.csv' : (quoteFile.files[0]?.name ?? 'CSVファイルを選択');
  calculateButton.disabled = !canCalculate();
}

function clearResult() {
  result = null;
  saveButton.disabled = true;
  element('total-label').textContent = '見積合計（税抜）';
  element('total-amount').textContent = '—';
  element('table-help').hidden = true;
  element('table-scroll').hidden = true;
  rowCount.hidden = true;
  priceErrors.hidden = true;
  resultRows.replaceChildren();
}

function updateInputs() {
  inputVersion += 1;
  clearResult();
  updateFileNames();
  showStatus(canCalculate()
    ? '「見積を計算」を押すと、明細と合計を確認できます。'
    : '価格表と見積明細を選択し、「見積を計算」を押してください。');
}

function renderRows(lines) {
  const fragment = document.createDocumentFragment();
  for (const line of lines) {
    const row = document.createElement('tr');
    const hasIssues = line.issues.length > 0;
    if (hasIssues) row.classList.add('invalid-row');

    createCell(row, line.line, 'line-number');
    const item = createCell(row, line.name || line.code || 'コード未入力', 'item-cell');
    if (line.name) {
      const code = document.createElement('span');
      code.className = 'cell-detail';
      code.textContent = line.code;
      item.append(code);
    }
    if (hasIssues) {
      const issue = document.createElement('span');
      issue.className = 'cell-detail issue';
      issue.textContent = line.issues.join(' ');
      item.append(issue);
    }
    createCell(row, line.quantityInput || '—', 'numeric');
    createCell(row, line.unitPrice ? yen(line.unitPrice) : '—', 'numeric');
    createCell(row, line.priceLine ?? '—', 'line-number');

    const discount = createCell(row, line.discount ? yen(line.discount) : '—', 'numeric');
    const discountInput = [line.rateInput && `${line.rateInput}%`, line.discountInput && `${line.discountInput} 円（指定）`]
      .filter(Boolean).join(' / ');
    if (discountInput) {
      const detail = document.createElement('span');
      detail.className = 'cell-detail';
      detail.textContent = discountInput;
      discount.append(detail);
    }
    createCell(row, line.beforeRounding ? yen(line.beforeRounding) : '—', 'numeric');
    createCell(row, line.amount === null ? '—' : yen(line.amount), 'numeric line-amount');
    fragment.append(row);
  }
  resultRows.replaceChildren(fragment);
}

function renderResult(calculation) {
  const invalidCount = calculation.lines.length - calculation.validCount;
  element('total-label').textContent = calculation.complete ? '見積合計（税抜）' : '計算済み分の小計（税抜）';
  element('total-amount').textContent = calculation.validCount ? yen(calculation.subtotal) : '—';
  rowCount.textContent = `${calculation.validCount} / ${calculation.lines.length} 行を計算`;
  rowCount.hidden = false;

  const roundingMessage = `端数処理は${calculation.rounding}です。`;
  if (calculation.complete) {
    showStatus(`${usingSample ? 'サンプル明細の' : ''}計算が完了しました。${roundingMessage}`, 'success');
  } else {
    const issues = [
      invalidCount && `見積明細 ${invalidCount} 行`,
      calculation.priceErrors.length && `価格表 ${calculation.priceErrors.length} 行`,
    ].filter(Boolean).join('、');
    showStatus(`${issues}に不備があり、見積合計は確定できません。${roundingMessage}`, 'warning');
  }

  if (calculation.priceErrors.length) {
    element('price-error-heading').textContent = `価格表の不備（${calculation.priceErrors.length} 行）`;
    const items = calculation.priceErrors.map(error => {
      const item = document.createElement('li');
      item.textContent = `${error.line} 行目　${error.message}`;
      return item;
    });
    element('price-error-list').replaceChildren(...items);
    priceErrors.hidden = false;
    priceErrors.open = true;
  }

  renderRows(calculation.lines);
  element('table-help').hidden = false;
  element('table-scroll').hidden = false;
  saveButton.disabled = false;
}

async function runCalculation() {
  if (!canCalculate()) return;
  const currentVersion = ++inputVersion;
  clearResult();
  calculateButton.disabled = true;
  showStatus('明細を読み込んでいます。');

  try {
    const [prices, lines] = usingSample
      ? [quoteSample.prices, quoteSample.lines]
      : await Promise.all([
        readFile(priceFile.files[0], '価格表'),
        readFile(quoteFile.files[0], '見積明細'),
      ]);
    if (currentVersion !== inputVersion) return;
    const calculation = quoteCalculator.calculate(prices, lines, rounding.value);
    renderResult(calculation);
    result = calculation;
  } catch (error) {
    if (currentVersion === inputVersion) {
      clearResult();
      showStatus(error.message, 'error');
    }
  } finally {
    if (currentVersion === inputVersion) calculateButton.disabled = !canCalculate();
  }
}

for (const input of [priceFile, quoteFile]) {
  input.addEventListener('change', () => {
    usingSample = false;
    updateInputs();
  });
}
rounding.addEventListener('change', updateInputs);
form.addEventListener('submit', event => {
  event.preventDefault();
  runCalculation();
});
element('try-sample').addEventListener('click', () => {
  usingSample = true;
  priceFile.value = '';
  quoteFile.value = '';
  updateFileNames();
  runCalculation();
});
element('download-prices').addEventListener('click', () => downloadCsv(`\uFEFF${quoteSample.prices}`, 'サンプル価格表.csv'));
element('download-lines').addEventListener('click', () => downloadCsv(`\uFEFF${quoteSample.lines}`, 'サンプル見積明細.csv'));
saveButton.addEventListener('click', () => {
  if (result) downloadCsv(quoteCalculator.resultCsv(result), result.complete ? '見積計算.csv' : '見積計算_要確認.csv');
});
