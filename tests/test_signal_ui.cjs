const test = require('node:test');
const assert = require('node:assert/strict');
const {signalRows, signalHtml} = require('../src/price_monitor/static/signal.js');

const payload = {
  disclaimer: 'Decision support only; not financial advice.',
  signals: {
    gasoil: {signal: 'request_quotes', reason: 'Forecast +3.1% within 7 days.'},
    brent: {signal: 'wait', reason: 'Forecast flat.'},
    bitume: {signal: 'insufficient_information', reason: 'No reliable forecast.'}
  }
};

test('each product gets a plain-language label and a tone', () => {
  const rows = signalRows(payload);
  assert.deepEqual(rows.map(row => row.name), ['Diesel', 'Brent', 'Bitumen']);
  assert.deepEqual(rows.map(row => row.tone), ['act', 'wait', 'unknown']);
  assert.equal(rows[0].text, 'Consider requesting quotes');
  assert.ok(!rows.some(row => /buy/i.test(row.text)), 'the card must never tell users to buy');
});

test('the card shows the reason and the disclaimer', () => {
  const html = signalHtml(payload);
  assert.match(html, /Forecast \+3\.1% within 7 days\./);
  assert.match(html, /not financial advice/);
});

test('server text is escaped and unknown signals degrade safely', () => {
  const html = signalHtml({signals: {gasoil: {signal: 'made_up', reason: '<img src=x onerror=alert(1)>'}}, disclaimer: '<b>x</b>'});
  assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('<b>'));
  assert.match(html, /Not enough reliable information/);
});

test('an empty payload renders nothing so the card stays hidden', () => {
  assert.equal(signalHtml({}), '');
  assert.equal(signalHtml(null), '');
});
