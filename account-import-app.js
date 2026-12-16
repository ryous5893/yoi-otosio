'use strict';

(() => {
  const element = id => document.getElementById(id);
  const fileInput = element('xml-files');
  const mappingInput = element('xml-mapping');
  const filter = element('xml-filter');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const reportButton = element('save-report');
  const status = element('status');
  const totals = element('xml-totals');
  const rowBody = element('xml-rows');
  let usingSample = false;
  let savedMapping = '';
  let result = null;
  let version = 0;

  function canCalculate() {
    return (usingSample || fileInput.files.length > 0) && mappingInput.value.trim() !== '';
  }

  function showStatus(message, kind = '') {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function clearResult() {
    result = null;
    saveButton.disabled = true;
    reportButton.disabled = true;
    element('xml-count').textContent = '—';
    totals.hidden = true;
    element('xml-results').hidden = true;
    rowBody.replaceChildren();
  }

  function updateInputs() {
    version += 1;
    clearResult();
    const count = usingSample ? accountImportSample.files.length : fileInput.files.length;
    element('xml-name').textContent = usingSample ? `サンプル ${count} 件`
      : (count > 1 ? `${count} 件のXML` : (fileInput.files[0]?.name ?? 'XMLファイルを選択'));
    calculateButton.disabled = !canCalculate();
    if (!count) showStatus('仕入先XMLを選択し、「XMLを変換」を押してください。');
    else if (!canCalculate()) showStatus('項目対応CSVを入力してください。');
    else showStatus('項目対応を確認し、「XMLを変換」を押してください。');
  }

  async function readXmlFile(file) {
    try {
      return { name: file.name, source: await file.arrayBuffer() };
    } catch {
      return { name: file.name, error: 'ファイルを読み込めません。' };
    }
  }

  function renderRows() {
    if (!result) return;
    const rows = filter.value === 'issues' ? result.rows.filter(row => row.issues.length) : result.rows;
    const fragment = document.createDocumentFragment();
    for (const entry of rows) {
      const row = document.createElement('tr');
      if (entry.issues.length) row.className = 'invalid-row';
      createCell(row, entry.name);
      createCell(row, entry.issues.length ? '要確認' : '変換可能');
      for (const item of result.mapping) createCell(row, (entry.values.get(item.field) ?? entry.raw.get(item.field)) || '—');
      createCell(row, entry.issues.join(' ') || '—', 'issue-cell');
      fragment.append(row);
    }
    rowBody.replaceChildren(fragment);
  }

  function renderResult(calculation) {
    element('xml-count').textContent = `${calculation.output.length} / ${calculation.rows.length} 件`;
    totals.textContent = `入力 ${yen(calculation.sourceTotal)} · 変換可能分 ${yen(calculation.outputTotal)}`;
    totals.hidden = false;
    if (calculation.complete) showStatus('入力と変換結果の請求額合計が一致しました。', 'success');
    else if (calculation.errorCount) showStatus(`${calculation.errorCount} 件に不備があります。確認結果を保存し、修正後に再変換してください。`, 'warning');
    else showStatus('入力と変換結果の請求額合計が一致しません。', 'error');

    element('xml-mapping-rows').replaceChildren(...calculation.mapping.map(item => {
      const row = document.createElement('tr');
      createCell(row, item.field);
      createCell(row, item.path);
      createCell(row, item.column);
      return row;
    }));
    element('xml-columns').replaceChildren(...['XMLファイル', '結果', ...calculation.mapping.map(item => item.column), '確認事項'].map(label => {
      const cell = document.createElement('th');
      cell.scope = 'col';
      cell.textContent = label;
      return cell;
    }));
    filter.value = 'all';
    element('xml-filter-field').hidden = !calculation.errorCount;
    renderRows();
    element('xml-results').hidden = false;
    saveButton.disabled = !calculation.complete;
    reportButton.disabled = false;
  }

  async function calculate() {
    if (!canCalculate()) return;
    const current = ++version;
    clearResult();
    calculateButton.disabled = true;
    showStatus('仕入先XMLを読み込んでいます。');
    try {
      const sources = usingSample ? accountImportSample.files : await Promise.all(Array.from(fileInput.files, readXmlFile));
      if (current !== version) return;
      result = accountImport.calculate(sources, mappingInput.value);
      renderResult(result);
    } catch (error) {
      if (current === version) {
        clearResult();
        element('mapping-editor').open = true;
        showStatus(error.message, 'error');
      }
    } finally {
      if (current === version) calculateButton.disabled = !canCalculate();
    }
  }

  fileInput.addEventListener('change', () => {
    if (usingSample) mappingInput.value = savedMapping;
    usingSample = false;
    updateInputs();
  });
  mappingInput.addEventListener('input', updateInputs);
  filter.addEventListener('change', renderRows);
  element('account-form').addEventListener('submit', event => {
    event.preventDefault();
    calculate();
  });
  element('try-sample').addEventListener('click', () => {
    if (!usingSample) savedMapping = mappingInput.value;
    usingSample = true;
    fileInput.value = '';
    mappingInput.value = accountImportSample.mapping;
    updateInputs();
    calculate();
  });
  element('download-mapping').addEventListener('click', () => downloadCsv(`\uFEFF${mappingInput.value}`, 'B57_項目対応.csv'));
  element('reset-mapping').addEventListener('click', () => {
    mappingInput.value = accountImportSample.mapping;
    updateInputs();
  });
  saveButton.addEventListener('click', () => {
    if (result?.complete) downloadCsv(accountImport.importCsv(result), 'B57_会計取込.csv');
  });
  reportButton.addEventListener('click', () => {
    if (result) downloadCsv(accountImport.reportCsv(result), 'B57_変換確認結果.csv');
  });
  mappingInput.value = accountImportSample.mapping;
})();
