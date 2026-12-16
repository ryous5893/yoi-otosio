'use strict';

(() => {
  const element = id => document.getElementById(id);
  const workflowInput = element('reconcile-workflow');
  const leftInput = element('reconcile-left');
  const rightInput = element('reconcile-right');
  const filter = element('reconcile-filter');
  const status = element('status');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const matchCount = element('reconcile-match-count');
  const reviewCount = element('reconcile-review-count');
  const resultSection = element('reconcile-results');
  const tableBody = element('reconcile-rows');
  const { workflows } = reconciliation;
  let usingSample = false;
  let result = null;
  let inputVersion = 0;

  function currentWorkflow() {
    return workflows[workflowInput.value];
  }

  function sampleName(side) {
    const label = side === 'left' ? '請求一覧' : currentWorkflow().rightLabel;
    return `${workflowInput.value}_サンプル${label}.csv`;
  }

  function canCalculate() {
    return usingSample || (leftInput.files.length > 0 && rightInput.files.length > 0);
  }

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    matchCount.textContent = '—';
    reviewCount.hidden = true;
    resultSection.hidden = true;
    tableBody.replaceChildren();
  }

  function updateInputs() {
    inputVersion += 1;
    clearResult();
    for (const [side, input] of [['left', leftInput], ['right', rightInput]]) {
      element(`reconcile-${side}-name`).textContent = usingSample ? sampleName(side) : (input.files[0]?.name ?? 'CSVファイルを選択');
    }
    calculateButton.disabled = !canCalculate();
    showStatus(canCalculate() ? '「照合する」を押すと、照合結果を確認できます。' : '2つの CSV を選択し、「照合する」を押してください。');
  }

  function updateWorkflow() {
    const workflow = currentWorkflow();
    usingSample = false;
    rightInput.value = '';
    element('reconcile-right-label').textContent = workflow.rightLabel;
    element('reconcile-right-help').textContent = workflow.rightHelp;
    element('download-right').textContent = workflowInput.value === 'B32' ? '入金サンプル' : '会計サンプル';
    element('right-line-header').textContent = workflowInput.value === 'B32' ? '入金CSV行' : '会計CSV行';
    element('right-amount-header').textContent = workflow.rightAmount;
    element('reconcile-table-help').textContent = `差額は${workflow.rightAmount}−請求額です。行番号は元の CSV ファイルでの位置です。`;
    updateInputs();
  }

  function appendDetail(cell, value) {
    if (!value) return;
    const detail = document.createElement('span');
    detail.className = 'cell-detail';
    detail.textContent = value;
    cell.append(detail);
  }

  function renderRows() {
    if (!result) return;
    const selected = filter.value;
    let entries = result.rows;
    if (selected === 'review') entries = entries.filter(row => row.review);
    else if (selected === 'invoice') entries = entries.filter(row => row.type === '請求別消込');
    else if (selected === 'payments') entries = entries.filter(row => row.type === '入金明細');
    else if (selected.startsWith('status:')) entries = entries.filter(row => row.status === selected.slice(7));

    const fragment = document.createDocumentFragment();
    for (const entry of entries) {
      const row = document.createElement('tr');
      if (entry.review) row.className = 'invalid-row';
      const statusCell = createCell(row, entry.status);
      if (result.code === 'B32') appendDetail(statusCell, entry.type);
      appendDetail(createCell(row, entry.invoiceNumber || '—'), entry.partners);
      createCell(row, entry.leftLines || '—', 'line-number');
      appendDetail(createCell(row, entry.rightLines || '—', 'line-number'), entry.references);
      createCell(row, entry.billed === null ? '—' : yen(entry.billed), 'numeric');
      createCell(row, entry.registered === null ? '—' : yen(entry.registered), 'numeric');
      const difference = entry.difference === null ? '—' : `${entry.difference > 0n ? '+' : ''}${yen(entry.difference)}`;
      createCell(row, difference, 'numeric line-amount');
      createCell(row, entry.note || '—', 'issue-cell');
      fragment.append(row);
    }
    tableBody.replaceChildren(fragment);
  }

  function renderResult(calculation, workflow) {
    matchCount.textContent = `${calculation.matchedCount} 件`;
    reviewCount.textContent = `確認対象 ${calculation.reviewCount} 行`;
    reviewCount.hidden = false;
    const counts = `請求一覧 ${calculation.invoiceCount} 行、${workflow.rightLabel} ${calculation.rightCount} 行を読み込みました。`;
    showStatus(counts, calculation.reviewCount ? 'warning' : 'success');
    element('reconcile-empty').hidden = Boolean(calculation.rows.length);
    element('reconcile-table').hidden = !calculation.rows.length;
    filter.replaceChildren(new Option('すべて', 'all'));
    if (calculation.reviewCount) filter.add(new Option('確認が必要な結果', 'review'));
    if (calculation.code === 'B32') {
      if (calculation.invoiceCount) filter.add(new Option('請求別消込', 'invoice'));
      if (calculation.rightCount) filter.add(new Option('入金明細', 'payments'));
    }
    for (const state of new Set(calculation.rows.map(row => row.status))) {
      filter.add(new Option(state, `status:${state}`));
    }
    renderRows();
    resultSection.hidden = false;
    saveButton.disabled = false;
  }

  async function calculate() {
    if (!canCalculate()) return;
    const version = ++inputVersion;
    const code = workflowInput.value;
    const workflow = workflows[code];
    clearResult();
    calculateButton.disabled = true;
    showStatus('照合する CSV を読み込んでいます。');
    try {
      const sample = reconciliationSamples[code];
      const [left, right] = usingSample ? [sample.left, sample.right] : await Promise.all([
        readFile(leftInput.files[0], '請求一覧'),
        readFile(rightInput.files[0], workflow.rightLabel),
      ]);
      if (version !== inputVersion) return;
      result = reconciliation.calculate(code, left, right);
      renderResult(result, workflow);
    } catch (error) {
      if (version === inputVersion) {
        clearResult();
        showStatus(error.message, 'error');
      }
    } finally {
      if (version === inputVersion) calculateButton.disabled = !canCalculate();
    }
  }

  workflowInput.addEventListener('change', updateWorkflow);
  for (const input of [leftInput, rightInput]) {
    input.addEventListener('change', () => {
      usingSample = false;
      updateInputs();
    });
  }
  filter.addEventListener('change', renderRows);
  element('reconcile-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    usingSample = true;
    leftInput.value = '';
    rightInput.value = '';
    updateInputs();
    calculate();
  });
  for (const side of ['left', 'right']) {
    element(`download-${side}`).addEventListener('click', () => {
      downloadCsv(`\uFEFF${reconciliationSamples[workflowInput.value][side]}`, sampleName(side));
    });
  }
  saveButton.addEventListener('click', () => {
    if (!result) return;
    const filename = `${result.code}_${currentWorkflow().title}${result.reviewCount ? '_要確認' : ''}.csv`;
    downloadCsv(reconciliation.resultCsv(result), filename);
  });

  updateWorkflow();
})();
