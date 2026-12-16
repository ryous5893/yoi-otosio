'use strict';

(() => {
  const element = id => document.getElementById(id);
  const workflowInput = element('checks-workflow');
  const fileInput = element('checks-file');
  const thresholdInput = element('checks-threshold');
  const categoriesInput = element('checks-categories');
  const filter = element('checks-filter');
  const status = element('status');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const secondary = element('checks-secondary');
  const details = element('checks-detail-rows');
  const { workflows } = workflowChecks;
  let sampleCode = '';
  let result = null;
  let inputVersion = 0;

  function currentWorkflow() {
    return workflows[workflowInput.value];
  }

  function sampleName() {
    return `${workflowInput.value}_サンプル${currentWorkflow().fileLabel}.csv`;
  }

  function hasSource() {
    return Boolean(sampleCode) || fileInput.files.length > 0;
  }

  function canCalculate() {
    return hasSource() && (workflowInput.value !== 'B34' || thresholdInput.value.trim() !== '');
  }

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    element('checks-results').hidden = true;
    element('checks-primary').textContent = '—';
    secondary.hidden = true;
    details.replaceChildren();
    element('checks-group-rows').replaceChildren();
  }

  function updateInputs() {
    inputVersion += 1;
    clearResult();
    const workflow = currentWorkflow();
    element('checks-filename').textContent = sampleCode ? sampleName() : (fileInput.files[0]?.name ?? 'CSVファイルを選択');
    calculateButton.disabled = !canCalculate();
    if (!hasSource()) {
      showStatus(`${workflow.fileLabel}を選択し、「明細を確認」を押してください。`);
    } else if (!canCalculate()) {
      showStatus('承認基準額を指定してください。');
    } else {
      showStatus('「明細を確認」を押すと、判定結果を確認できます。');
    }
  }

  function clearSample() {
    if (sampleCode === 'B34') {
      thresholdInput.value = '';
      categoriesInput.value = '';
    }
    sampleCode = '';
  }

  function updateWorkflow() {
    clearSample();
    fileInput.value = '';
    const workflow = currentWorkflow();
    const approval = workflowInput.value === 'B34';
    element('checks-file-label').textContent = workflow.fileLabel;
    element('checks-file-help').textContent = workflow.help;
    element('checks-primary-label').textContent = workflow.primaryLabel;
    element('checks-approval-rules').hidden = !approval;
    thresholdInput.disabled = !approval;
    categoriesInput.disabled = !approval;
    updateInputs();
  }

  function renderDetails() {
    if (!result) return;
    const value = filter.value;
    let visible = result.rows;
    if (value === 'invalid') visible = visible.filter(row => row.issues.length);
    else if (value.startsWith('status:')) visible = visible.filter(row => row.status === value.slice(7));
    else if (value.startsWith('group:')) visible = visible.filter(row => row.groupIds.includes(Number(value.slice(6))));

    const fragment = document.createDocumentFragment();
    for (const entry of visible) {
      const row = document.createElement('tr');
      if (entry.issues.length || entry.status === '二重請求候補') row.className = 'invalid-row';
      createCell(row, entry.line, 'line-number');
      createCell(row, entry.status);
      for (const input of entry.inputs) createCell(row, input || '—');
      createCell(row, [entry.reason, ...entry.issues].filter(Boolean).join(' ') || '—', 'issue-cell');
      fragment.append(row);
    }
    details.replaceChildren(fragment);
  }

  function renderGroups(groups) {
    const fragment = document.createDocumentFragment();
    for (const group of groups) {
      const row = document.createElement('tr');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'text-button candidate-link';
      button.textContent = `候補 ${group.id}`;
      button.setAttribute('aria-label', `候補 ${group.id} の明細を表示`);
      button.addEventListener('click', () => {
        filter.value = `group:${group.id}`;
        renderDetails();
        filter.focus();
      });
      row.insertCell().append(button);
      createCell(row, group.status);
      createCell(row, group.supplier);
      createCell(row, group.lines.join('、'), 'line-number');
      createCell(row, group.reason, 'issue-cell');
      fragment.append(row);
    }
    element('checks-group-rows').replaceChildren(fragment);
    element('checks-groups').hidden = !groups.length;
  }

  function renderResult(calculation) {
    element('checks-primary').textContent = `${calculation.primaryCount} 件`;
    const countText = calculation.code === 'B34'
      ? `承認対象額 ${yen(calculation.primaryAmount)}`
      : `候補グループ ${calculation.groups.length} 組`;
    secondary.textContent = `${countText} · 入力要確認 ${calculation.invalidCount} 行`;
    secondary.hidden = false;
    const criteria = calculation.code === 'B34' ? `承認基準額は ${yen(calculation.threshold)}です。` : '';
    const warnings = calculation.invalidCount > 0 || (calculation.code === 'B35' && calculation.primaryCount > 0);
    showStatus(`${calculation.rows.length} 行を確認しました。${criteria}`, warnings ? 'warning' : 'success');
    element('checks-detail-columns').replaceChildren(
      ...['CSVの行', '結果', ...calculation.columns, '確認根拠・入力不備'].map(label => {
        const cell = document.createElement('th');
        cell.scope = 'col';
        cell.textContent = label;
        return cell;
      })
    );
    filter.replaceChildren(new Option('すべて', 'all'));
    for (const state of new Set(calculation.rows.map(row => row.status))) {
      filter.add(new Option(state, `status:${state}`));
    }
    if (calculation.invalidCount && calculation.code === 'B35') filter.add(new Option('入力不備のある明細', 'invalid'));
    for (const group of calculation.groups) filter.add(new Option(`候補 ${group.id} · ${group.status}`, `group:${group.id}`));
    renderGroups(calculation.groups);
    renderDetails();
    element('checks-results').hidden = false;
    saveButton.disabled = false;
  }

  async function calculate() {
    if (!canCalculate()) return;
    const version = ++inputVersion;
    const code = workflowInput.value;
    const workflow = workflows[code];
    clearResult();
    calculateButton.disabled = true;
    showStatus(`${workflow.fileLabel}を読み込んでいます。`);
    try {
      const source = sampleCode ? checkSamples[code].source : await readFile(fileInput.files[0], workflow.fileLabel);
      if (version !== inputVersion) return;
      result = workflowChecks.calculate(code, source, { threshold: thresholdInput.value, categories: categoriesInput.value });
      renderResult(result);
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
    clearSample();
    updateInputs();
  });
  thresholdInput.addEventListener('input', updateInputs);
  categoriesInput.addEventListener('input', updateInputs);
  filter.addEventListener('change', renderDetails);
  element('checks-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    sampleCode = workflowInput.value;
    fileInput.value = '';
    const sample = checkSamples[sampleCode];
    if (sampleCode === 'B34') {
      thresholdInput.value = sample.threshold;
      categoriesInput.value = sample.categories;
    }
    updateInputs();
    calculate();
  });
  element('download-sample').addEventListener('click', () => {
    downloadCsv(`\uFEFF${checkSamples[workflowInput.value].source}`, sampleName());
  });
  saveButton.addEventListener('click', () => {
    if (!result) return;
    const filename = `${result.code}_${currentWorkflow().title}.csv`;
    downloadCsv(workflowChecks.resultCsv(result), filename);
  });

  updateWorkflow();
})();
