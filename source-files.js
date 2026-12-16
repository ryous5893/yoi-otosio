'use strict';

const sourceFiles = (() => {
  const maxEntryBytes = 64 * 1024 * 1024;
  const crcTable = Uint32Array.from({ length: 256 }, (_, value) => {
    for (let bit = 0; bit < 8; bit += 1) value = (value >>> 1) ^ ((value & 1) ? 0xedb88320 : 0);
    return value;
  });

  function verifyCrc(bytes, expected, name) {
    let crc = 0xffffffff;
    for (const byte of bytes) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 0xff];
    if (((crc ^ 0xffffffff) >>> 0) !== expected) throw new Error(`ZIP内の「${name}」の内容が壊れています。`);
    return bytes;
  }

  function decode(bytes) {
    if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le', { fatal: true }).decode(bytes);
    if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder('utf-16be', { fatal: true }).decode(bytes);
    try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
    catch { return new TextDecoder('shift_jis', { fatal: true }).decode(bytes); }
  }

  function parseXml(source, label) {
    if (/<!\s*(?:DOCTYPE|ENTITY)\b/i.test(source)) throw new Error(`${label}に対応外のDTD宣言があります。`);
    const document = new DOMParser().parseFromString(source, 'application/xml');
    if (!document.documentElement || document.getElementsByTagNameNS('*', 'parsererror').length) {
      throw new Error(`${label}のXML構文を確認してください。`);
    }
    return document;
  }

  function openZip(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const u16 = at => view.getUint16(at, true);
    const u32 = at => view.getUint32(at, true);
    const endSignature = 0x06054b50;
    let end = bytes.length - 22;
    const minimum = Math.max(0, end - 65535);
    while (end >= minimum && (u32(end) !== endSignature || end + 22 + u16(end + 20) !== bytes.length)) end -= 1;
    if (end < minimum || u16(end + 4) || u16(end + 6) || u16(end + 8) !== u16(end + 10)) {
      throw new Error('ZIPまたはExcelのファイル構造を確認してください。');
    }
    const count = u16(end + 10);
    const centralStart = u32(end + 16);
    let cursor = centralStart;
    const centralEnd = cursor + u32(end + 12);
    if (centralEnd > end || count === 0xffff) throw new Error('このZIP形式には対応していません。');
    const entries = new Map();
    for (let index = 0; index < count; index += 1) {
      if (cursor + 46 > centralEnd || u32(cursor) !== 0x02014b50) throw new Error('ZIPの項目一覧が壊れています。');
      const filenameSize = u16(cursor + 28);
      const next = cursor + 46 + filenameSize + u16(cursor + 30) + u16(cursor + 32);
      if (next > centralEnd) throw new Error('ZIPの項目一覧が壊れています。');
      const name = decode(bytes.subarray(cursor + 46, cursor + 46 + filenameSize)).replaceAll('\\', '/');
      if (entries.has(name)) throw new Error(`ZIPに同名の項目があります（${name}）。`);
      entries.set(name, { flags: u16(cursor + 8), method: u16(cursor + 10), compressed: u32(cursor + 20),
        size: u32(cursor + 24), offset: u32(cursor + 42), crc: u32(cursor + 16) });
      cursor = next;
    }

    async function read(name) {
      const entry = entries.get(name);
      if (!entry) throw new Error(`ファイル「${name}」が見つかりません。`);
      const { offset, size, compressed, method, flags, crc } = entry;
      if (offset + 30 > centralStart || u32(offset) !== 0x04034b50 || size > maxEntryBytes || (flags & 1)) {
        throw new Error(`「${name}」を読み込めません。暗号化やZIPの構造を確認してください。`);
      }
      const start = offset + 30 + u16(offset + 26) + u16(offset + 28);
      if (start + compressed > centralStart) throw new Error(`ZIP内の「${name}」が壊れています。`);
      const data = bytes.subarray(start, start + compressed);
      if (method === 0 && data.length === size) return verifyCrc(data, crc, name);
      if (method !== 8) throw new Error(`「${name}」の圧縮方式には対応していません。`);
      const reader = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader();
      const result = new Uint8Array(size);
      let written = 0;
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          if (written + value.length > size) throw new Error(`ZIP内の「${name}」のサイズが一致しません。`);
          result.set(value, written);
          written += value.length;
        }
      } finally { await reader.cancel().catch(() => {}); }
      if (written !== size) throw new Error(`ZIP内の「${name}」のサイズが一致しません。`);
      return verifyCrc(result, crc, name);
    }

    return { names: [...entries.keys()], read };
  }

  function workbookPath(target) {
    const parts = target.startsWith('/') ? [] : ['xl'];
    for (const part of target.split('/')) {
      if (part === '..') parts.pop();
      else if (part && part !== '.') parts.push(part);
    }
    return parts.join('/');
  }

  function childText(element, tag) {
    return [...element.children].find(child => child.localName === tag)?.textContent ?? '';
  }

  function textRuns(element) {
    return [...element.getElementsByTagNameNS('*', 't')]
      .filter(node => node.parentElement.localName !== 'rPh').map(node => node.textContent).join('');
  }

  function excelNumber(value, context) {
    const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
    if (!match || Math.abs(Number(match[4] ?? 0)) > 308) throw new Error(`${context}の数値を確認してください。`);
    const [, sign, integer, fractional = '', exponent = '0'] = match;
    const digits = integer + fractional;
    const point = integer.length + Number(exponent);
    const whole = (point > 0 ? digits.slice(0, point).padEnd(point, '0') : '0').replace(/^0+(?=\d)/, '');
    const fraction = (point < 0 ? '0'.repeat(-point) + digits : digits.slice(point)).replace(/0+$/, '');
    const magnitude = fraction ? `${whole}.${fraction}` : whole;
    return sign === '-' && magnitude !== '0' ? `-${magnitude}` : magnitude;
  }

  function sheetRows(document, strings, label) {
    const rows = [];
    const lines = [];
    let line = 0;
    const sheetData = document.getElementsByTagNameNS('*', 'sheetData')[0];
    for (const row of sheetData?.children ?? []) {
      line = Number(row.getAttribute('r')) || line + 1;
      const cells = [];
      for (const cell of row.children) {
        const letters = /^[A-Z]+/.exec(cell.getAttribute('r') ?? '')?.[0];
        if (!letters) continue;
        const column = [...letters].reduce((number, char) => number * 26 + char.charCodeAt(0) - 64, 0);
        if (column > 16384) throw new Error(`${label}に範囲外のセルがあります。`);
        const type = cell.getAttribute('t');
        const value = childText(cell, 'v');
        if (type === 'e' || (type === 's' && (!/^\d+$/.test(value) || strings[value] === undefined))) {
          throw new Error(`${label}のセル ${cell.getAttribute('r')} を確認してください。`);
        }
        if (!value && cell.getElementsByTagNameNS('*', 'f').length) {
          throw new Error(`${label}のセル ${cell.getAttribute('r')} に保存済みの数式結果がありません。`);
        }
        let text = value;
        if (type === 's') text = strings[value];
        else if (type === 'inlineStr') text = textRuns(cell);
        else if (value && (type === 'n' || !type)) text = excelNumber(value, `${label}のセル ${cell.getAttribute('r')}`);
        cells[column - 1] = text;
      }
      while (cells.length && !cells.at(-1)) cells.pop();
      if (cells.some(Boolean)) {
        rows.push(cells);
        lines.push(line);
      }
    }
    // Padding is needed because Excel omits blank cells at the end of each row.
    const width = rows[0]?.length ?? 0;
    const text = accounting.writeCsv(rows.map(row => Array.from({ length: Math.max(width, row.length) }, (_, index) => row[index] ?? '')));
    return { text, lines };
  }

  async function readWorkbook(bytes, sheetNames) {
    const book = openZip(bytes);
    const xml = async name => parseXml(decode(await book.read(name)), name);
    const [workbook, relations] = await Promise.all([xml('xl/workbook.xml'), xml('xl/_rels/workbook.xml.rels')]);
    const paths = new Map([...relations.getElementsByTagNameNS('*', 'Relationship')]
      .filter(rel => rel.getAttribute('TargetMode') !== 'External')
      .map(rel => [rel.getAttribute('Id'), workbookPath(rel.getAttribute('Target') ?? '')]));
    const sheets = new Map([...workbook.getElementsByTagNameNS('*', 'sheet')].map(sheet => [sheet.getAttribute('name'),
      [...sheet.attributes].find(attribute => attribute.localName === 'id')?.value]));
    const strings = book.names.includes('xl/sharedStrings.xml')
      ? [...(await xml('xl/sharedStrings.xml')).getElementsByTagNameNS('*', 'si')].map(textRuns) : [];
    return new Map(await Promise.all(sheetNames.map(async name => {
      const path = paths.get(sheets.get(name));
      if (!path) throw new Error(`Excelにシート「${name}」がありません。`);
      return [name, sheetRows(await xml(path), strings, name)];
    })));
  }

  async function readSource(file, code, workflow) {
    let bytes = new Uint8Array(await file.arrayBuffer());
    const ext = file.name.split('.').at(-1).toLowerCase();
    const expected = workflow.input.split('.').at(-1);
    if (ext === 'zip') {
      const zip = openZip(bytes);
      const paths = zip.names.filter(name => new RegExp(`(?:^|/)${code}_[^/]+/[^/]+$`).test(name)
        && name.endsWith(`/${workflow.input}`));
      if (paths.length !== 1) throw new Error(`ZIPから ${code} の「${workflow.input}」を一意に特定できません。`);
      bytes = await zip.read(paths[0]);
    } else if (ext !== expected) {
      throw new Error(`${code} の入力には「${workflow.input}」か配布ZIPを指定してください。`);
    }
    if (workflow.sheets) return readWorkbook(bytes, workflow.sheets);
    return expected === 'xml' ? accounting.decodeXml(bytes) : decode(bytes);
  }

  return { parseXml, readSource };
})();
