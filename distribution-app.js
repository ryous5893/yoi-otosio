'use strict';

(() => {
  const element = id => document.getElementById(id);
  const workflowInput = element('distribution-workflow');
  const fileInput = element('distribution-file');
  const cutoff = element('distribution-cutoff');
  const month = element('distribution-month');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const status = element('status');
  const total = element('distribution-total');
  const body = element('distribution-rows');
  const { workflows } = distribution;
  let result = null;
  let version = 0;

  for (const [code, workflow] of Object.entries(workflows)) {
    workflowInput.add(new Option(`${code} ${workflow.title}`, code));
  }
  const requested = new URLSearchParams(location.search).get('work');
  if (Object.hasOwn(workflows, requested)) workflowInput.value = requested;

  function showStatus(text, kind = '') {
    status.textContent = text;
    status.dataset.kind = kind;
  }

  function ready() {
    return Boolean(fileInput.files.length)
      && (cutoff.disabled || cutoff.validity.valid) && (month.disabled || month.validity.valid);
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    total.hidden = true;
    element('distribution-count').textContent = '—';
    element('distribution-results').hidden = true;
    body.replaceChildren();
  }

  function update() {
    version += 1;
    clearResult();
    const code = workflowInput.value;
    const workflow = workflows[code];
    cutoff.disabled = code !== 'B33';
    month.disabled = code !== 'B37';
    element('distribution-cutoff-field').hidden = cutoff.disabled;
    element('distribution-month-field').hidden = month.disabled;
    const sheetInfo = workflow.sheets ? `（${workflow.sheets.join('、')}）` : '';
    element('distribution-help').textContent = `対象ファイルは ${workflow.input}${sheetInfo} です。`;
    element('distribution-name').textContent = fileInput.files[0]?.name ?? 'ファイルを選択';
    element('distribution-output-name').textContent = workflow.output;
    calculateButton.disabled = !ready();
    showStatus(ready() ? '「処理する」を押すと CSV の内容を確認できます。'
      : fileInput.files.length ? '日付の条件を指定してください。' : '入力ファイルを選択してください。');
  }

  function render(workflow, calculation) {
    element('distribution-count').textContent = `${calculation.rows.length} 行`;
    if (calculation.total !== null) {
      total.textContent = `出力の金額合計 ${yen(calculation.total)}`;
      total.hidden = false;
    }
    const detail = calculation.detail ? ` ${calculation.detail}。` : '';
    const warnings = calculation.warnings ?? [];
    const message = `${calculation.sourceCount} 件の入力を確認し、${calculation.rows.length} 行を出力しました。${detail}`;
    showStatus([message, ...warnings].join(' '), warnings.length ? 'warning' : 'success');
    element('distribution-columns').replaceChildren(...workflow.columns.map(label => {
      const cell = document.createElement('th');
      cell.scope = 'col';
      cell.textContent = label;
      return cell;
    }));
    const fragment = document.createDocumentFragment();
    for (const values of calculation.rows) {
      const row = document.createElement('tr');
      for (const value of values) createCell(row, value, typeof value === 'bigint' || typeof value === 'number' ? 'numeric' : '');
      fragment.append(row);
    }
    body.replaceChildren(fragment);
    element('distribution-results').hidden = false;
    saveButton.disabled = false;
  }

  async function process() {
    if (!ready()) return;
    const current = ++version;
    const code = workflowInput.value;
    const workflow = workflows[code];
    clearResult();
    calculateButton.disabled = true;
    showStatus('入力ファイルを読み込んでいます。');
    try {
      const source = await sourceFiles.readSource(fileInput.files[0], code, workflow);
      if (current !== version) return;
      result = workflow.calculate(source, { cutoff: cutoff.value, month: month.value });
      render(workflow, result);
    } catch (error) {
      if (current === version) {
        clearResult();
        showStatus(error.message, 'error');
      }
    } finally {
      if (current === version) calculateButton.disabled = !ready();
    }
  }

  workflowInput.addEventListener('change', update);
  fileInput.addEventListener('change', update);
  cutoff.addEventListener('input', update);
  month.addEventListener('input', update);
  element('distribution-form').addEventListener('submit', event => {
    event.preventDefault();
    process();
  });
  saveButton.addEventListener('click', () => {
    if (!result) return;
    const workflow = workflows[workflowInput.value];
    downloadCsv(distribution.resultCsv(workflow, result), workflow.output);
  });
  update();
})();
