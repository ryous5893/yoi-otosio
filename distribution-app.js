'use strict';

(() => {
  const element = id => document.getElementById(id);
  const tabList = element('business-tabs');
  const tabPanel = element('business-panel');
  const fileInput = element('distribution-file');
  const cutoff = element('distribution-cutoff');
  const month = element('distribution-month');
  const calculateButton = element('calculate');
  const saveButton = element('save-result');
  const status = element('status');
  const total = element('distribution-total');
  const body = element('distribution-rows');
  const { workflows } = distribution;
  const labels = {
    B01: '見積計算', B31: '税率別請求', B32: '入金消込', B33: '期限超過',
    B34: '承認確認', B35: '二重請求', B36: '部署別経費', B37: '支払予定',
    B38: '会計突合', B40: '精算集計', B57: 'XML取込',
  };
  const codes = Object.keys(workflows);
  const tabs = new Map();
  let activeCode = '';
  let result = null;
  let version = 0;

  for (const code of codes) {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.id = `business-tab-${code}`;
    tab.className = 'business-tab';
    tab.title = workflows[code].title;
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', tabPanel.id);

    const identifier = document.createElement('span');
    identifier.className = 'business-tab-code';
    identifier.textContent = code;
    const label = document.createElement('span');
    label.textContent = labels[code];
    tab.append(identifier, label);
    tab.addEventListener('click', () => selectWorkflow(code));
    tabs.set(code, tab);
    tabList.append(tab);
  }

  function activate(code) {
    if (activeCode === code) return;
    const previousFile = fileInput.files[0];
    if (activeCode && previousFile && !/\.zip$/i.test(previousFile.name)) fileInput.value = '';
    activeCode = code;
    for (const [id, tab] of tabs) {
      tab.setAttribute('aria-selected', String(id === code));
      tab.tabIndex = id === code ? 0 : -1;
    }
    const selectedTab = tabs.get(code);
    tabPanel.setAttribute('aria-labelledby', selectedTab.id);
    if (tabList.contains(document.activeElement)) selectedTab.focus({ preventScroll: true });
    element('business-title').textContent = workflows[code].title;
    document.title = `${workflows[code].title} · 見積・請求・経理照合`;
    update();
  }

  function selectWorkflow(code) {
    activate(code);
    if (location.hash !== `#${code}`) location.hash = code;
  }

  function syncLocation() {
    const hashCode = location.hash.slice(1);
    const requested = new URLSearchParams(location.search).get('work');
    activate(tabs.has(hashCode) ? hashCode : tabs.has(requested) ? requested : codes[0]);
  }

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
    const code = activeCode;
    const workflow = workflows[code];
    cutoff.disabled = code !== 'B33';
    month.disabled = code !== 'B37';
    element('distribution-cutoff-field').hidden = cutoff.disabled;
    element('distribution-month-field').hidden = month.disabled;
    const sheetInfo = workflow.sheets ? `（${workflow.sheets.join('、')}）` : '';
    fileInput.accept = `.zip,.${workflow.input.split('.').at(-1)}`;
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
    const code = activeCode;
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

  tabList.addEventListener('keydown', event => {
    const index = codes.indexOf(activeCode);
    let next;
    if (event.key === 'ArrowRight') next = (index + 1) % codes.length;
    else if (event.key === 'ArrowLeft') next = (index + codes.length - 1) % codes.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = codes.length - 1;
    else return;
    event.preventDefault();
    selectWorkflow(codes[next]);
  });
  window.addEventListener('hashchange', syncLocation);
  fileInput.addEventListener('change', update);
  cutoff.addEventListener('input', update);
  month.addEventListener('input', update);
  element('distribution-form').addEventListener('submit', event => {
    event.preventDefault();
    process();
  });
  saveButton.addEventListener('click', () => {
    if (!result) return;
    const workflow = workflows[activeCode];
    downloadCsv(distribution.resultCsv(workflow, result), workflow.output);
  });
  syncLocation();
})();
