'use strict';

(() => {
  const element = id => document.getElementById(id);
  const workflowInput = element('ledger-workflow');
  const fileInput = element('ledger-file');
  const criterionInput = element('ledger-criterion');
  const filter = element('ledger-filter');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const status = element('status');
  const resultSection = element('ledger-results');
  const secondary = element('ledger-secondary');
  const rowCount = element('ledger-row-count');
  const detailRows = element('ledger-detail-rows');
  const { workflows } = ledgerCalculator;
  let usingSample = false;
  let result = null;
  let inputVersion = 0;

  function selectedWorkflow() {
    return workflows[workflowInput.value];
  }

  function sampleName() {
    return `サンプル${selectedWorkflow().fileLabel}.csv`;
  }

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function canCalculate() {
    return (usingSample || fileInput.files.length > 0) && criterionInput.validity.valid;
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    resultSection.hidden = true;
    secondary.hidden = true;
    rowCount.hidden = true;
    const workflow = selectedWorkflow();
    element('ledger-total-label').textContent = workflow.primaryLabel ?? workflow.totalLabel;
    element('ledger-total').textContent = '—';
    detailRows.replaceChildren();
  }

  function updateInputs() {
    inputVersion += 1;
    clearResult();
    const workflow = selectedWorkflow();
    element('ledger-filename').textContent = usingSample ? sampleName() : (fileInput.files[0]?.name ?? 'CSVファイルを選択');
    calculateButton.disabled = !canCalculate();
    if (!usingSample && !fileInput.files.length) {
      showStatus(`${workflow.fileLabel}を選択し、「明細を集計」を押してください。`);
    } else if (!criterionInput.validity.valid) {
      showStatus(`${workflow.criterionLabel}を指定してください。`);
    } else {
      showStatus('「明細を集計」を押すと、件数・金額と元の明細を確認できます。');
    }
  }

  function updateWorkflow() {
    usingSample = false;
    fileInput.value = '';
    const workflow = selectedWorkflow();
    element('ledger-file-label').textContent = workflow.fileLabel;
    element('ledger-help').textContent = `必須列は${workflow.required.join('、')}です。`;
    const hasCriterion = Boolean(workflow.criterionType);
    element('ledger-criterion-field').hidden = !hasCriterion;
    criterionInput.disabled = !hasCriterion;
    criterionInput.required = hasCriterion;
    if (hasCriterion) {
      const now = new Date();
      const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
      criterionInput.type = workflow.criterionType;
      criterionInput.value = workflow.criterionType === 'month' ? month : `${month}-${String(now.getDate()).padStart(2, '0')}`;
      element('ledger-criterion-label').textContent = workflow.criterionLabel;
      element('ledger-criterion-help').textContent = workflow.criterionHelp;
    } else {
      criterionInput.value = '';
    }
    updateInputs();
  }

  function renderDetails() {
    if (!result) return;
    let rows = result.rows;
    if (filter.value === 'issues') rows = result.errors;
    else if (filter.value === 'excluded') rows = result.excluded;
    else if (filter.value !== 'all') {
      const group = result.summary[Number(filter.value)].name;
      rows = rows.filter(row => row.amount !== null && row.group === group);
    }
    const fragment = document.createDocumentFragment();
    for (const entry of rows) {
      const row = document.createElement('tr');
      if (entry.issues.length) row.className = 'invalid-row';
      createCell(row, entry.line, 'line-number');
      for (const value of entry.inputs) createCell(row, value || '—');
      createCell(row, entry.group);
      createCell(row, entry.amount === null ? '—' : yen(entry.amount), 'numeric line-amount');
      createCell(row, entry.issues.join(' '), entry.issues.length ? 'issue issue-cell' : '');
      fragment.append(row);
    }
    detailRows.replaceChildren(fragment);
  }

  function renderResults(calculation, workflow) {
    const primary = calculation.summary.find(group => group.name === workflow.primaryGroup);
    const amount = workflow.primaryGroup ? (primary?.amount ?? 0n) : calculation.total.amount;
    element('ledger-total').textContent = calculation.total.count || !calculation.invalidCount ? yen(amount) : '—';
    if (calculation.invalidCount) {
      element('ledger-total-label').textContent += '（集計済み分）';
    }
    if (workflow.primaryGroup && calculation.total.count) {
      secondary.textContent = `${workflow.totalLabel} ${yen(calculation.total.amount)} · 期限超過 ${primary?.count ?? 0} 件`;
      secondary.hidden = false;
    }
    rowCount.textContent = `${calculation.total.count} / ${calculation.rows.length} 行を集計`;
    rowCount.hidden = false;

    const issues = [];
    if (calculation.invalidCount) issues.push(`入力不備 ${calculation.invalidCount} 行を集計から除外しました。`);
    const unclassifiedCount = calculation.errors.length - calculation.invalidCount;
    if (unclassifiedCount) issues.push(`未分類 ${unclassifiedCount} 行の金額は精算合計に含めています。`);
    if (calculation.excluded.length) issues.push(`対象月外 ${calculation.excluded.length} 行を集計から除外しました。`);
    const prefix = calculation.criterion ? `${workflow.criterionLabel} ${calculation.criterion}。` : '';
    showStatus(prefix + (issues.join(' ') || '集計が完了しました。'), calculation.errors.length ? 'warning' : 'success');

    element('ledger-summary-heading').textContent = `${workflow.groupLabel}別の内訳`;
    element('ledger-summary-label').textContent = workflow.groupLabel;
    element('ledger-summary-table').hidden = !calculation.summary.length;
    element('ledger-empty-summary').hidden = Boolean(calculation.summary.length);
    const summaryRows = calculation.summary.map(group => {
      const row = document.createElement('tr');
      createCell(row, group.name);
      createCell(row, group.count, 'numeric');
      createCell(row, yen(group.amount), 'numeric line-amount');
      return row;
    });
    element('ledger-summary-rows').replaceChildren(...summaryRows);

    element('ledger-detail-columns').replaceChildren(
      ...['CSVの行', ...calculation.columns, '集計区分', '集計額', '確認事項'].map(label => {
        const cell = document.createElement('th');
        cell.scope = 'col';
        cell.textContent = label;
        return cell;
      })
    );
    filter.replaceChildren(new Option('すべて', 'all'));
    if (calculation.errors.length) filter.add(new Option('確認が必要な明細', 'issues'));
    if (calculation.excluded.length) filter.add(new Option('対象月外', 'excluded'));
    calculation.summary.forEach((group, index) => filter.add(new Option(group.name, String(index))));
    renderDetails();
    resultSection.hidden = false;
    saveButton.disabled = false;
  }

  async function calculate() {
    if (!canCalculate()) return;
    const version = ++inputVersion;
    const code = workflowInput.value;
    const workflow = selectedWorkflow();
    clearResult();
    calculateButton.disabled = true;
    showStatus(`${workflow.fileLabel}を読み込んでいます。`);
    try {
      const source = usingSample ? ledgerSamples[code].source : await readFile(fileInput.files[0], workflow.fileLabel);
      if (version !== inputVersion) return;
      result = ledgerCalculator.calculate(code, source, criterionInput.value);
      renderResults(result, workflow);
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
  fileInput.addEventListener('change', () => {
    usingSample = false;
    updateInputs();
  });
  criterionInput.addEventListener('input', updateInputs);
  filter.addEventListener('change', renderDetails);
  element('ledger-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    usingSample = true;
    fileInput.value = '';
    criterionInput.value = ledgerSamples[workflowInput.value].criterion ?? '';
    updateInputs();
    calculate();
  });
  element('download-sample').addEventListener('click', () => {
    downloadCsv(`\uFEFF${ledgerSamples[workflowInput.value].source}`, sampleName());
  });
  saveButton.addEventListener('click', () => {
    if (!result) return;
    const filename = `${result.code}_${selectedWorkflow().title}${result.errors.length ? '_要確認' : ''}.csv`;
    downloadCsv(ledgerCalculator.resultCsv(result), filename);
  });

  updateWorkflow();
})();
