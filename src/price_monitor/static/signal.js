/* Quote-timing card: decision support for when to request supplier quotes. */
(() => {
  const names = { gasoil: 'Diesel', brent: 'Brent', bitume: 'Bitumen' };
  const labels = {
    request_quotes: { text: 'Consider requesting quotes', tone: 'act' },
    wait: { text: 'No need to request quotes yet', tone: 'wait' },
    insufficient_information: { text: 'Not enough reliable information', tone: 'unknown' }
  };
  const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));

  function signalRows(payload) {
    return Object.entries(payload?.signals || {}).map(([product, item]) => ({
      product, name: names[product] || product, ...(labels[item.signal] || labels.insufficient_information),
      signal: item.signal, reason: item.reason || ''
    }));
  }

  function signalHtml(payload) {
    const rows = signalRows(payload);
    if (!rows.length) return '';
    const items = rows.map(row => `<li class="signal-item signal-${escape(row.tone)}"><div class="signal-head"><strong>${escape(row.name)}</strong><span class="signal-badge">${escape(row.text)}</span></div><p>${escape(row.reason)}</p></li>`).join('');
    return `<ul class="signal-list">${items}</ul><p class="signal-disclaimer">${escape(payload.disclaimer || '')}</p>`;
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { signalRows, signalHtml };
  if (typeof document === 'undefined') return;

  const panel = document.querySelector('#quote-signal');
  const body = document.querySelector('#quote-signal-body');
  let request = 0;
  async function load() {
    if (!panel || !body) return;
    const current = ++request;
    try {
      if (window.PriceMonitorAuth?.ready) await window.PriceMonitorAuth.ready;
      const fetcher = window.PriceMonitorAuth?.fetch || fetch;
      const response = await fetcher('/api/procurement-signal', { cache: 'no-store' });
      if (!response.ok) throw new Error('unavailable');
      const payload = await response.json();
      if (current !== request) return;
      const html = signalHtml(payload);
      panel.hidden = !html;
      body.innerHTML = html;
    } catch {
      // The card is optional: without access to private quotes it stays hidden.
      if (current === request) { panel.hidden = true; body.innerHTML = ''; }
    }
  }
  globalThis.PriceMonitorSignal = { load };
  load();
})();
