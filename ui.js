'use strict';

const numberFormat = new Intl.NumberFormat('ja-JP');

function yen(value) {
  const [whole, fraction] = String(value).split('.');
  const amount = numberFormat.format(BigInt(whole));
  return `${fraction ? `${amount}.${fraction}` : amount} 円`;
}

async function readFile(file, label) {
  try {
    const bytes = await file.arrayBuffer();
    try {
      return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    } catch {
      return new TextDecoder('shift_jis', { fatal: true }).decode(bytes);
    }
  } catch {
    throw new Error(`${label}を読み込めませんでした。UTF-8またはShift_JISのCSVファイルを選択してください。`);
  }
}

function createCell(row, value, className = '') {
  const cell = row.insertCell();
  cell.className = className;
  cell.textContent = value;
  return cell;
}

function downloadCsv(content, filename) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
