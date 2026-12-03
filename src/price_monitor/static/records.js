/* Correct or delete the prices and budgets people entered themselves. */
(() => {
  const editing = { price: null, budget: null };
  const endpoints = { price: '/api/observations', budget: '/api/procurements' };
  // A budget prepared from a quote keeps the quote's amounts; these stay open.
  const openWithQuote = ['purchase_date', 'budget_amount', 'notes'];
  const quotedFields = ['product', 'supplier', 'quantity', 'currency', 'unit_price', 'exchange_rate', 'transport_cost',
    'insurance_cost', 'inspection_cost', 'duties_cost', 'taxes_cost', 'storage_cost', 'heating_cost', 'finance_cost'];
  const today = () => new Date().toISOString().slice(0, 10);
  const priceForm = $('#bitumen-form');
  const budgetForm = $('#procurement-form');
  const field = (form, name) => form.elements.namedItem(name);

  function setMode(kind, correcting) {
    if (kind === 'price') {
      $('#bitumen-title').textContent = correcting ? 'Correct bitumen price' : 'New bitumen price';
      $('#bitumen-save').innerHTML = `${correcting ? 'Save correction' : 'Save observation'} <span>→</span>`;
      $('#bitumen-cancel').hidden = !correcting;
    } else {
      $('#procurement-title').textContent = correcting ? 'Correct a budget' : 'Prepare a budget';
      $('#procurement-save').innerHTML = `${correcting ? 'Save correction' : 'Calculate purchase impact'} <span>→</span>`;
      $('#procurement-cancel').hidden = !correcting;
    }
  }

  function lockQuotedFields(locked) {
    quotedFields.forEach(name => { field(budgetForm, name).disabled = locked; field(budgetForm, name).readOnly = false; });
    $('#procurement-other-costs').querySelectorAll('input,button').forEach(control => { control.disabled = locked; });
    $('#procurement-add-cost').disabled = locked;
  }

  function reset(kind) {
    editing[kind] = null;
    setMode(kind, false);
    if (kind === 'price') {
      priceForm.reset();
      field(priceForm, 'source_date').value = today();
      return;
    }
    budgetForm.reset();
    resetProcurementQuoteLink();
    lockQuotedFields(false);
    setCostItems($('#procurement-other-costs'));
    field(budgetForm, 'purchase_date').value = today();
    field(budgetForm, 'exchange_rate').value = '1';
    updateProcurementUnits();
  }

  function editPrice(row) {
    reset('price');
    editing.price = row;
    field(priceForm, 'price').value = row.price;
    field(priceForm, 'source_date').value = String(row.source_date).slice(0, 10);
    field(priceForm, 'source').value = row.source;
    field(priceForm, 'notes').value = row.notes || '';
    setMode('price', true);
    window.location.hash = '#nouveau-prix';
  }

  function editBudget(row) {
    reset('budget');
    editing.budget = row;
    const currency = field(budgetForm, 'currency');
    if (![...currency.options].some(option => option.value === row.currency)) currency.add(new Option(row.currency, row.currency));
    [...quotedFields, ...openWithQuote].forEach(name => { field(budgetForm, name).value = row[name] ?? ''; });
    field(budgetForm, 'purchase_date').value = String(row.purchase_date).slice(0, 10);
    setCostItems($('#procurement-other-costs'), row.other_costs);
    if (row.quote_id != null) {
      lockQuotedFields(true);
      $('#procurement-quote-link').textContent = `This budget uses quote #${row.quote_id}, version ${row.quote_version}. Only the purchase date, planned budget, and note can change.`;
      $('#procurement-quote-link').hidden = false;
    }
    updateProcurementUnits();
    setMode('budget', true);
    window.location.hash = '#budget';
  }

  /* Where the form's submit goes: a new record, or the one being corrected. */
  function target(kind, data) {
    const row = editing[kind];
    if (!row) return { url: endpoints[kind], method: 'POST', data };
    let body = { ...data };
    if (kind === 'budget') {
      delete body.quote_id;
      delete body.quote_version;
      if (row.quote_id != null) body = Object.fromEntries(openWithQuote.map(name => [name, data[name]]));
    }
    return { url: `${endpoints[kind]}/${row.id}`, method: 'PUT', data: body };
  }

  function reload(kind) {
    if (kind === 'price') { loadDashboard(); loadHistory(historyPage); } else loadProcurements();
  }

  async function remove(kind, row) {
    const description = kind === 'price'
      ? `the price of ${row.price} ${displayUnit(row.unit)} dated ${formatDate(row.source_date)}`
      : `the budget for ${row.supplier} dated ${formatDate(row.purchase_date)}`;
    if (!window.confirm(`Delete ${description}? This cannot be undone.`)) return;
    try {
      const response = await protectedFetch(`${endpoints[kind]}/${row.id}`, { method: 'DELETE' });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Could not delete this record.');
      if (editing[kind]?.id === row.id) reset(kind);
      showToast(kind === 'price' ? 'Price deleted.' : 'Budget deleted.');
    } catch (error) { showToast(error.message, true); }
    reload(kind);
  }

  document.addEventListener('click', event => {
    const button = event.target.closest('[data-record-edit],[data-record-delete]');
    if (!button) return;
    const kind = button.dataset.recordEdit || button.dataset.recordDelete;
    const rows = kind === 'price' ? historyRows : procurementRows;
    const row = rows.find(item => item.id === Number(button.dataset.recordId));
    if (!row) return;
    if (button.dataset.recordDelete) remove(kind, row);
    else if (kind === 'price') editPrice(row);
    else editBudget(row);
  });
  $('#bitumen-cancel').addEventListener('click', () => reset('price'));
  $('#procurement-cancel').addEventListener('click', () => reset('budget'));

  globalThis.PriceMonitorRecords = { target, reset, isEditing: kind => Boolean(editing[kind]) };
})();
