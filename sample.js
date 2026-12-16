'use strict';

const quoteSample = {
  prices: [
    '品目コード,品目名,単価',
    'P001,標準部品,1250',
    'P002,取付部品,333',
    'P003,消耗品,120',
    'P004,補助部品,1',
    'P005,"取付金具, 小",800',
    'P006,作業時間,499',
  ].join('\r\n') + '\r\n',
  lines: [
    '品目コード,数量,値引率(%),値引額',
    ...Array.from({ length: 5 }, () => [
      'P001,2,10,',
      'P002,3,,75',
      'P003,4,,',
      'P004,1,50,',
      'P005,1.25,,0.51',
      'P006,0.5,,',
    ]).flat(),
  ].join('\r\n') + '\r\n',
};

const invoiceSample = [
  '請求書番号,品目名,税抜金額,税率',
  ...[
    ['INV-001', [101, 102, 75, 50]],
    ['INV-002', [103, 104, 40, 30]],
  ].flatMap(([invoiceNumber, amounts]) => [
    ['標準税率の商品', '10%', 15],
    ['軽減税率の商品', '8%', 15],
    ['非課税の明細', '非課税', 5],
    ['対象外の明細', '対象外', 5],
  ].flatMap(([name, rate, count], index) => Array.from({ length: count }, (_, line) =>
    [invoiceNumber, `${name}${line + 1}`, amounts[index], rate].join(',')
  ))),
].join('\r\n') + '\r\n';

function ledgerSample(header, pattern, copies) {
  const lines = Array.from({ length: copies }, () => pattern).flat();
  return [header, ...lines.map((line, index) => `${String(index + 1).padStart(3, '0')},${line}`)].join('\r\n') + '\r\n';
}

const ledgerSamples = {
  B33: {
    criterion: '2026-04-10',
    source: ledgerSample('請求書番号,支払期限,請求額,入金額', [
      '2026-04-09,1000,200', '2026-04-10,1200,0', '2026-04-11,750,250',
      '2026-04-08,400,400', '2026-04-01,300,0',
    ], 16),
  },
  B36: {
    criterion: '2026-04',
    source: ledgerSample('明細番号,経費日,部署,金額', [
      '2026-04-01,製造,1200', '2026-04-15,営業,800', '2026-04-30,製造,500',
      '2026-04-20,管理,300', '2026-05-01,営業,900',
    ], 30),
  },
  B40: {
    source: ledgerSample('明細番号,支払方法,金額', [
      '現金,1200', '振込,3000', 'クレカ,700', 'QR決済,400', '設備引落票,250',
    ], 20),
  },
};

const reconciliationSamples = (() => {
  const csv = (header, rows) => [header, ...rows.map(row => row.join(','))].join('\r\n') + '\r\n';
  const numbered = (first, count) => Array.from({ length: count }, (_, offset) => [
    `INV-${String(first + offset).padStart(3, '0')}`, 2000 + first + offset, 'C-E',
  ]);
  const deposits = [
    ['INV-001', 1000, 'C-A'], ['INV-002', 700, 'C-A'], ['INV-002', 800, 'C-A'],
    ['INV-003', 400, 'C-A'], ['INV-004', 900, 'C-A'], ['', 600, 'C-B'], ['', 700, 'C-C'],
    ['INV-999', 950, 'C-D'], ['', 9800, ''], ...numbered(9, 52),
  ];
  const accountingEntries = [
    ['INV-001', 1000], ['INV-002', 1400], ['INV-004', 500], ['INV-004', 500],
    ...numbered(5, 46).map(([number, amount]) => [number, amount]), ['INV-999', 2800],
  ];
  return {
    B32: {
      left: csv('請求書番号,請求額,取引先コード', [
        ['INV-001', 1000, 'C-A'], ['INV-002', 1500, 'C-A'], ['INV-003', 900, 'C-A'], ['INV-004', 800, 'C-A'],
        ['INV-005', 600, 'C-B'], ['INV-006', 600, 'C-B'], ['INV-007', 700, 'C-C'], ['INV-008', 1000, 'C-D'],
        ...numbered(9, 52),
      ]),
      right: csv('入金番号,請求書番号,入金額,取引先コード', deposits.map((row, index) => [`PAY-${index + 1}`, ...row])),
    },
    B38: {
      left: csv('請求書番号,請求額,取引先コード', [
        ['INV-001', 1000, 'C-A'], ['INV-002', 1500, 'C-A'], ['INV-003', 900, 'C-A'], ['INV-004', 1000, 'C-A'],
        ...numbered(5, 46),
      ]),
      right: csv('伝票番号,請求書番号,会計登録額', accountingEntries.map((row, index) => [`AC-${index + 1}`, ...row])),
    },
  };
})();

const checkSamples = {
  B34: {
    threshold: '10000',
    categories: '交際費',
    source: ledgerSample('明細番号,費目,金額', [
      '交通費,9999', '備品,10000', '出張費,10001', '交際費,500',
      '交際費,15000', '通信費,0', ',2000', '備品,未入力',
    ], 10),
  },
  B35: {
    source: [
      '仕入先,請求番号,請求額,請求日',
      'S01,A-001,12000,2026-04-01',
      'S01,ａ－００１,12000,2026-04-02',
      'S01,A-001,12500,2026-04-03',
      'S02,B-001,12500,2026-04-04',
      'S02,B-002,12500,2026-04-04',
      'S02,B-003,12500,2026-04-05',
      'S03,B-001,12500,2026-04-04',
      'S04,,500,2026-04-06',
      'S04,,500,2026-04-06',
      'S04,C-005,700,2026-04-06',
      'S05,T-001,未入力,2026-04-07',
      'S06,D-001,9000,2026-04-31',
      'S06,D-001,9000,2026-04-08',
    ].join('\r\n') + '\r\n',
  },
};

const supplierSample = {
  purchases: ledgerSample('仕入番号,仕入先コード,仕入日,仕入額', [
    'S001,2026-04-20,1000', 'S001,2026-04-21,2000', 'S002,2026-02-27,3000',
    'S003,2026-05-10,4000', 'S004,2026-02-28,5000',
  ], 12),
  terms: [
    '仕入先コード,締日,支払月,支払日,休日調整',
    'S001,20,翌月,月末,翌営業日', 'S002,月末,当月,月末,調整なし',
    'S003,10,翌月,5,前営業日', 'S004,31,翌々月,15,翌営業日',
  ].join('\r\n') + '\r\n',
  holidays: '日付\r\n2026-06-01\r\n2026-06-05\r\n',
};

const accountImportSample = {
  mapping: [
    '項目,XMLパス,出力列',
    '仕入先コード,/Invoice/Supplier/Code,取引先コード',
    '請求番号,/Invoice/InvoiceNumber,請求書番号',
    '請求日,/Invoice/InvoiceDate,請求日',
    '請求額,/Invoice/TotalAmount,請求金額',
    '消費税額,/Invoice/TaxAmount,消費税額',
    '通貨,/Invoice/TotalAmount/@currency,通貨',
    '摘要,/Invoice/Description,摘要',
  ].join('\n'),
  files: Array.from({ length: 40 }, (_, index) => {
    const number = index + 1;
    const id = String(number).padStart(3, '0');
    const day = String(index % 28 + 1).padStart(2, '0');
    return {
      name: `invoice-${id}.xml`,
      source: [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<Invoice xmlns="urn:sample:supplier-invoice">',
        `  <Supplier><Code>S${String(index % 4 + 1).padStart(3, '0')}</Code></Supplier>`,
        `  <InvoiceNumber>INV-${id}</InvoiceNumber>`,
        `  <InvoiceDate>2026-04-${day}</InvoiceDate>`,
        `  <TotalAmount currency="JPY">${1000 + number * 10}</TotalAmount>`,
        `  <TaxAmount>${100 + number}</TaxAmount>`,
        `  <Description>仕入明細 ${number} &amp; 手数料</Description>`,
        '</Invoice>',
      ].join('\n') + '\n',
    };
  }),
};
