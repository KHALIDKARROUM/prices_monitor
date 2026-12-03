const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../src/price_monitor/static/records.js'), 'utf8');

function records({ confirm = true, history = [], budgets = [] } = {}) {
  const elements = new Map();
  const element = () => ({
    value: '', hidden: false, disabled: false, textContent: '', innerHTML: '', listeners: {}, options: [{ value: 'USD' }],
    add(option) { this.options.push(option); },
    addEventListener(type, listener) { this.listeners[type] = listener; },
    querySelectorAll: () => [], reset() { this.fields?.forEach(field => { field.value = ''; }); }
  });
  const $ = selector => {
    if (!elements.has(selector)) {
      const item = element();
      item.fields = new Map();
      item.elements = { namedItem: name => { if (!item.fields.has(name)) item.fields.set(name, element()); return item.fields.get(name); } };
      elements.set(selector, item);
    }
    return elements.get(selector);
  };
  const requests = [];
  let click;
  const context = vm.createContext({
    $, historyRows: history, procurementRows: budgets, historyPage: 1,
    window: { location: { hash: '' }, confirm: () => confirm },
    document: { addEventListener: (type, listener) => { click = listener; } },
    protectedFetch: async (url, options) => { requests.push([options.method, url]); return { ok: true, json: async () => ({}) }; },
    resetProcurementQuoteLink() {}, setCostItems() {}, updateProcurementUnits() {},
    showToast() {}, loadDashboard() {}, loadHistory() {}, loadProcurements() {},
    displayUnit: unit => unit, formatDate: value => value, Option: function (value) { return { value }; }
  });
  vm.runInContext(source, context);
  const press = (action, kind, id) => click({ target: { closest: () => ({ dataset: {
    [action === 'edit' ? 'recordEdit' : 'recordDelete']: kind, recordId: String(id) } }) } });
  return { $, context, press, requests, api: context.PriceMonitorRecords };
}

const savedPrice = { id: 7, price: 510, unit: 'USD/tonne', source_date: '2026-09-02', source: 'ABC', notes: 'Q3' };
const savedBudget = { id: 3, product: 'bitume', supplier: 'ABC', quantity: 10, purchase_date: '2026-10-01', currency: 'CHF',
  unit_price: 500, exchange_rate: 1.1, notes: '', budget_amount: null, other_costs: [], quote_id: null };

test('a new entry is posted, and an edited price is sent to its own address', () => {
  const { $, press, api } = records({ history: [savedPrice] });
  assert.equal(api.target('price', {}).method, 'POST');
  press('edit', 'price', 7);
  assert.equal($('#bitumen-form').elements.namedItem('price').value, 510);
  assert.equal($('#bitumen-title').textContent, 'Correct bitumen price');
  assert.equal($('#bitumen-cancel').hidden, false);
  const { url, method } = api.target('price', { price: '505' });
  assert.deepEqual([method, url], ['PUT', '/api/observations/7']);
  $('#bitumen-cancel').listeners.click();
  assert.equal(api.target('price', {}).method, 'POST');
});

test('editing a budget fills the form, including an unlisted currency', () => {
  const { $, press, api } = records({ budgets: [savedBudget] });
  press('edit', 'budget', 3);
  const form = $('#procurement-form').elements;
  assert.equal(form.namedItem('supplier').value, 'ABC');
  assert.ok(form.namedItem('currency').options.some(option => option.value === 'CHF'));
  const request = api.target('budget', { quantity: '12', quote_id: '', quote_version: '' });
  assert.equal(request.url, '/api/procurements/3');
  assert.equal('quote_id' in request.data, false);
});

test('a quote budget only sends the date, budget and note', () => {
  const { $, press, api } = records({ budgets: [{ ...savedBudget, quote_id: 4, quote_version: 2 }] });
  press('edit', 'budget', 3);
  assert.equal($('#procurement-form').elements.namedItem('unit_price').disabled, true);
  assert.equal($('#procurement-form').elements.namedItem('notes').disabled, false);
  const { data } = api.target('budget', { purchase_date: '2026-10-02', budget_amount: '5', notes: 'n', quote_id: '' });
  assert.deepEqual(Object.keys(data), ['purchase_date', 'budget_amount', 'notes']);
});

test('deleting asks first and does nothing when declined', async () => {
  const declined = records({ confirm: false, history: [savedPrice] });
  declined.press('delete', 'price', 7);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(declined.requests, []);
  const accepted = records({ history: [savedPrice] });
  accepted.press('delete', 'price', 7);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(accepted.requests, [['DELETE', '/api/observations/7']]);
});
