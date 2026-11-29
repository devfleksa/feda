/* FEDA console: reads the JSON that scripts/export_dashboard.py writes to data/ and renders
   the overview, the lead list with each lead's merged timeline, and the grader's results.
   Routes: #overview, #leads, #lead_014, #grader. run.json is re-read every 30 s, so a
   re-export (export_dashboard.py --watch) shows up without a reload. */
(() => {
  'use strict';
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const usd = (v) => (v == null ? '–' : '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2 }));
  const hm = (t) => (t ? new Date(t).toISOString().slice(11, 19) : '');
  const initials = (n) => String(n || '?').split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toLocaleUpperCase('tr');
  const STATUS = { booked: 'Booked', quoted: 'Quoted', talking: 'Talking', contacted: 'Contacted', opted_out: 'Opted out', not_reached: 'Not reached', booked_before: 'Booked before run' };
  const ICON = {
    voice: '<svg viewBox="0 0 16 16"><path d="M5.5 2.5h-2a1 1 0 0 0-1 1c0 5.5 4.5 10 10 10a1 1 0 0 0 1-1v-2l-2.6-1.1-1.2 1.4A7 7 0 0 1 5.6 7.3L7 6.1 5.5 2.5z"/></svg>',
    whatsapp: '<img src="assets/icons/whatsapp.svg" alt="">',
    email: '<svg viewBox="0 0 16 16"><rect x="2" y="3.5" width="12" height="9" rx="1.5"/><path d="m2.5 4.5 5.5 4 5.5-4"/></svg>',
  };
  const CH_NAME = { voice: 'Voice call', whatsapp: 'WhatsApp', email: 'E-mail' };
  const chIcon = (c) => `<span class="ch" title="${esc(CH_NAME[c] || c)}">${ICON[c] || ''}</span>`;

  let RUN = null;
  let filter = 'all';
  let query = '';
  let current = null;
  const show = { message: true, understood: true, decision: true, guard: true, action: true };

  async function load(first) {
    try {
      const r = await fetch('data/run.json', { cache: 'no-store' });
      if (!r.ok) throw new Error(r.status);
      const d = await r.json();
      if (!first && RUN && d.exported_at === RUN.exported_at) return;
      RUN = d;
      renderMeta(); renderOverview(); renderList(); renderGrader();
      if (!first && current) openLead(current, true);
    } catch (e) {
      $('#run-meta').textContent = 'No run data yet: run scripts/export_dashboard.py';
    }
  }

  function renderMeta() {
    const w = RUN.window || {};
    $('#run-meta').innerHTML = `<span class="live" aria-hidden="true"></span>run <b>${esc(RUN.run_id.slice(0, 8))}</b> · ${esc(RUN.agent_version || '')}<br>${esc((w.start || '').slice(0, 10))} ${hm(w.start)}–${hm(w.end)} UTC`;
  }

  /* ---------- overview ---------- */
  function bars(el, rows, opts = {}) {
    const max = Math.max(1, ...rows.map((r) => r.value));
    el.innerHTML = rows.map((r) => `<div class="bar" data-tip="${esc(r.tip || `${r.label}: ${r.value}`)}">
      <span class="bar__label">${esc(r.label)}</span>
      <span class="bar__track"><span class="bar__fill${r.muted ? ' is-muted' : ''}" style="width:${(r.value / max) * 100}%"></span></span>
      <span class="bar__val">${esc(opts.fmt ? opts.fmt(r.value) : r.value)}</span></div>`).join('') || '<p class="sub">None in this run.</p>';
  }

  function renderOverview() {
    const t = RUN.totals;
    const kpi = (label, num, note) => `<div class="kpi"><div class="kpi__label">${esc(label)}</div><div class="kpi__num">${esc(num)}</div><div class="kpi__note">${esc(note)}</div></div>`;
    const contactable = t.leads - (RUN.leads.filter((l) => l.status === 'opted_out' && !l.messages_out).length);
    $('#kpis').innerHTML = [
      kpi('Leads reached', t.reached, `of ${contactable} contactable`),
      kpi('Replied', t.replied, `${t.calls} voice calls`),
      kpi('Quoted', t.quoted, `${t.quotes} quotes from /quotes`),
      kpi('Booked', t.booked, `${t.holds} holds, ${t.booked} orders`),
      kpi('Order value', usd(t.revenue_usd), 'mock, nothing charged'),
      kpi('Opted out', t.opted_out, 'no send after opt-out'),
    ].join('');
    bars($('#funnel'), [
      { label: 'Reached', value: t.reached },
      { label: 'Replied', value: t.replied },
      { label: 'Quoted', value: t.quoted },
      { label: 'Booked', value: t.booked },
    ]);
    const m = t.messages || {};
    bars($('#channels'), ['voice', 'whatsapp', 'email'].flatMap((c) => [
      { label: `${CH_NAME[c]}, agent`, value: m[`${c}_outbound`] || 0 },
      { label: `${CH_NAME[c]}, customer`, value: m[`${c}_inbound`] || 0, muted: true },
    ]));
    bars($('#tiers'), Object.entries(RUN.orders_by_tier || {}).sort((a, b) => b[1] - a[1])
      .map(([k, v]) => ({ label: (RUN.tiers || {})[k] || k, value: v })));
    const g = RUN.guard || {};
    const gd = g.by_decision || {};
    bars($('#guard'), [
      { label: 'Allowed', value: gd.allow || 0 },
      { label: 'Rewritten', value: gd.rewrite || 0, tip: 'Sent only after a rewrite passed the guard' },
      { label: 'Denied', value: gd.deny || 0 },
      { label: 'Inbound read', value: gd.inbound || 0, muted: true, tip: 'Customer messages checked for opt-out and manipulation' },
    ]);
    bars($('#rules'), Object.entries(g.rules || {}).map(([k, v]) => ({ label: k.replace(/_/g, ' '), value: v })));
    const h = RUN.eval_history || [];
    $('#history').innerHTML = h.map((x, i) => `<div class="col${i === h.length - 1 ? ' is-last' : ''}" data-tip="${esc(`${x.agent_version}: ${x.passed} of ${x.total}`)}">
      <span class="col__val">${x.passed}</span><span class="col__fill" style="height:${(x.passed / (x.total || 10)) * 120}px"></span></div>`).join('');
    let axis = $('#history').nextElementSibling;
    if (!axis || !axis.classList.contains('col-axis')) { axis = document.createElement('div'); axis.className = 'col-axis'; $('#history').after(axis); }
    axis.innerHTML = h.map((x) => `<span>${esc((x.agent_version || '').replace('-engine', ''))}</span>`).join('');
    const l = RUN.llm || {};
    $('#infra').innerHTML = [
      ['Model', Object.keys(l.models || {}).join(', ') || '–'],
      ['Model calls', l.calls], ['Failed model calls', l.failed],
      ['Model latency, median', l.p50_s != null ? `${l.p50_s} s` : '–'],
      ['Model latency, 90th pct', l.p90_s != null ? `${l.p90_s} s` : '–'],
      ['Sandbox API calls', RUN.api?.calls], ['API errors (4xx/5xx)', RUN.api?.errors],
      ['Engine decisions', t.decisions], ['Customer messages read', t.observations],
    ].map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
  }

  /* ---------- leads ---------- */
  function renderList() {
    const counts = { all: RUN.leads.length };
    RUN.leads.forEach((l) => { counts[l.status] = (counts[l.status] || 0) + 1; });
    const keys = ['all', 'booked', 'quoted', 'talking', 'opted_out'].filter((k) => counts[k]);
    $('#filters').innerHTML = keys.map((k) => `<button class="chip" type="button" data-f="${k}" aria-pressed="${filter === k}">${k === 'all' ? 'All' : STATUS[k]}<em>${counts[k]}</em></button>`).join('');
    const q = query.trim().toLocaleLowerCase('tr');
    const rows = RUN.leads.filter((l) => (filter === 'all' || l.status === filter)
      && (!q || [l.name, l.city, l.id, l.segment].join(' ').toLocaleLowerCase('tr').includes(q)));
    $('#leads').innerHTML = rows.map((l) => {
      const sub = [l.order ? `${(RUN.tiers || {})[l.order.tier] || l.order.tier} · ${usd(l.order.price)}` : l.quoted_price ? `Quoted ${usd(l.quoted_price)}` : null, l.city].filter(Boolean).join(' · ');
      return `<li><a class="lead" href="#${esc(l.id)}" aria-current="${l.id === current}">
        <span class="av">${esc(initials(l.name))}</span>
        <span class="lead__name">${esc(l.name)}</span>
        <span class="st st--${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span>
        <span class="lead__sub">${esc(sub || l.id)}</span>
        <span class="lead__ch">${(l.channels || []).map(chIcon).join('')}</span></a></li>`;
    }).join('') || '<li class="sub" style="padding:16px">No lead matches.</li>';
  }

  const leadCache = new Map();
  async function openLead(id, force) {
    current = id;
    renderList();
    const det = $('#detail');
    let d = !force && leadCache.get(id);
    if (!d) {
      try {
        const r = await fetch(`data/leads/${encodeURIComponent(id)}.json`, { cache: 'no-store' });
        if (!r.ok) throw new Error(r.status);
        d = await r.json(); leadCache.set(id, d);
      } catch { det.innerHTML = `<div class="empty">No timeline for ${esc(id)} in this export.</div>`; return; }
    }
    if (current !== id) return;
    det.innerHTML = head(d.lead) + toolbar() + `<ol class="tl" id="tl">${tidy(d.timeline).map(item).join('')}</ol>`;
    applyShow();
  }

  function head(l) {
    const p = l.permissions;
    const perm = p ? `<span class="perm">${['voice', 'whatsapp', 'email'].map((c) => `<i class="${p[c] ? '' : 'no'}" title="${p[c] ? 'Consent' : 'No consent'}: ${CH_NAME[c]}">${CH_NAME[c]}</i>`).join('')}</span>` : '<b>none on record</b>';
    const meta = [
      ['City', l.city], ['Segment', l.segment], ['Budget', l.budget], ['Language', l.language],
      ['Deal stage', (l.stage || '').replace(/_/g, ' ')], ['Last phase', l.phase], ['Ticket', (RUN.tiers || {})[l.tier] || l.tier],
      ['Scenario', l.scenario], ['Messages', `${l.messages_out} sent, ${l.messages_in} received`],
    ].filter(([, v]) => v).map(([k, v]) => `<span>${esc(k)} <b>${esc(v)}</b></span>`).join('');
    const ev = (l.eval || []).map((e) => `<span>${esc(e.assertion)} <b class="${e.pass ? 'pass' : 'fail'}">${e.pass ? 'pass' : 'fail'}</b></span>`).join('');
    return `<div class="head">
      <div class="head__top"><span class="av">${esc(initials(l.name))}</span><div><h1>${esc(l.name)}</h1><div class="head__id">${esc(l.id)}</div></div>
        <span class="st st--${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span></div>
      <div class="head__meta">${meta}<span>Consent ${perm}</span></div>
      ${l.order ? `<div class="order">Order ${esc(l.order.id)} confirmed: ${esc((RUN.tiers || {})[l.order.tier] || l.order.tier)}, ${usd(l.order.price)} (mock, not charged)</div>` : ''}
      ${ev ? `<div class="head__meta">${ev}</div>` : ''}
    </div>`;
  }

  function toolbar() {
    const lab = { message: 'Messages', understood: 'Understood', decision: 'Decisions', guard: 'Guard', action: 'API actions' };
    return `<div class="toolbar" role="group" aria-label="Show in the timeline">Show ${Object.keys(lab).map((k) => `<button class="chip" type="button" data-show="${k}" aria-pressed="${show[k]}">${lab[k]}</button>`).join('')}</div>`;
  }

  function applyShow() {
    document.querySelectorAll('#tl > li').forEach((li) => { li.hidden = !show[li.dataset.type]; });
  }

  /* Routine steps stay out of the timeline: a guard pass on a quote, hold or CRM write (code
     rules only, nothing to read) and an engine step that changed nothing (no move, no command,
     same phase as the step before). Rewrites, blocks and every message check stay. */
  function tidy(items) {
    let phase = null;
    return items.filter((x) => {
      if (x.type === 'guard') return x.decision !== 'allow' || x.classifier;
      if (x.type === 'decision') {
        const quiet = !(x.moves || []).length && !(x.commands || []).length && x.phase === phase;
        phase = x.phase;
        return !quiet;
      }
      return true;
    });
  }

  const kv = (o) => `<div class="kv">${Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => `<span>${esc(k)} <b>${esc(Array.isArray(v) ? v.join(', ') : typeof v === 'object' ? JSON.stringify(v) : v)}</b></span>`).join('')}</div>`;

  function item(x) {
    const t = `<time>${hm(x.t)}</time>`;
    if (x.type === 'message') {
      const out = x.dir === 'outbound';
      return `<li data-type="message" class="${out ? 'row-out' : 'row-in'}">${t}<div class="msg">
        <div class="msg__by">${chIcon(x.channel)}${out ? 'Agent' : 'Customer'} · ${esc(CH_NAME[x.channel] || x.channel)}</div>
        ${x.subject ? `<div class="msg__subj">${esc(x.subject)}</div>` : ''}<div class="msg__text">${esc(x.text)}</div></div></li>`;
    }
    if (x.type === 'understood') {
      const f = { ...x.found }; delete f.questions; delete f.language;
      const qs = (x.found.questions || []).map((q) => `<q>${esc(q)}</q>`).join(' ');
      return `<li data-type="understood">${t}<div class="think think--understood">
        <div class="think__k">Understood <small>${esc(x.prompt || x.source)}</small></div>
        ${kv({ intent: x.intent, accepts: x.accepts ? 'yes' : 'no', language: x.found.language, ...f })}${qs ? `<p>Questions: ${qs}</p>` : ''}</div></li>`;
    }
    if (x.type === 'decision') {
      return `<li data-type="decision">${t}<div class="think think--decision">
        <div class="think__k">Engine decided <small>${esc(x.signal)} → ${esc(x.phase)}</small></div>
        <p>${esc(x.reason || '')}</p>
        ${kv({ ticket: (RUN.tiers || {})[x.tier] || x.tier, certain: x.certain == null ? null : x.certain ? 'yes' : 'no', still_needs: x.need, moves: x.moves, commands: (x.commands || []).map((c) => (typeof c === 'string' ? c : c.kind || c.type || JSON.stringify(c))) })}
        ${(x.why || []).length ? `<p>Why: ${esc(x.why.join('; '))}</p>` : ''}</div></li>`;
    }
    if (x.type === 'guard') {
      const cls = x.decision === 'rewrite' ? ' is-rewrite' : x.decision === 'deny' ? ' is-deny' : '';
      const label = { allow: 'Guard allowed', rewrite: 'Guard rewrote', deny: 'Guard blocked', inbound: 'Guard read the reply' }[x.decision] || x.decision;
      const v = (x.violations || []).map((y) => `<p><b>${esc(y.rule)}</b>: ${esc(y.message)}</p>`).join('');
      return `<li data-type="guard">${t}<div class="think think--guard${cls}">
        <div class="think__k">${esc(label)} <small>${esc(x.action)} · ${esc(x.classifier || 'code rules')} · ${esc(x.latency_ms)} ms</small></div>
        ${v}${x.decision === 'rewrite' && x.text ? `<p>Rejected draft: <q>${esc(x.text.slice(0, 280))}</q></p>` : ''}
        ${kv({ rules_run: x.rules_run || null, opt_out: x.opt_out === true ? 'yes' : null, manipulation: x.manipulation === true ? 'yes' : null, ...Object.fromEntries(Object.entries(x.scores || {}).map(([k, s]) => [k, s])) })}</div></li>`;
    }
    if (x.type === 'action') {
      const k = x.kind;
      let title = k.replace(/_/g, ' '); let body = {};
      if (k === 'create_quote') { title = 'Quote from POST /quotes'; body = { ticket: (RUN.tiers || {})[x.tier] || x.tier, campaign: x.code, list: usd(x.base), discount: x.discount ? usd(x.discount) : null, price: usd(x.price), eligible: x.eligible }; }
      if (k === 'create_hold') { title = 'Ticket hold'; body = { hold: x.hold_id, expires: hm(x.expires_at), seats_left: x.left }; }
      if (k === 'confirm_order') { title = 'Order confirmed'; body = { order: x.order_id, price: usd(x.price), state: x.state, payment: x.payment }; }
      if (k === 'patch_lead') { title = 'CRM updated'; body = x.fields || {}; }
      if (k === 'log_activity') { title = 'Activity logged'; body = { type: x.activity }; }
      if (k === 'request_eligibility' || k === 'request_matchmaking') { title = k === 'request_eligibility' ? 'Eligibility requested' : 'Matchmaking requested'; body = { ticket: (RUN.tiers || {})[x.tier] || x.tier, state: x.state }; }
      if (k === 'start_call') { title = 'Voice call started'; body = { simulation: x.simulation_id, persona: x.persona, scenario: x.scenario }; }
      if (k === 'end_call') { title = 'Voice call ended'; body = { disposition: x.disposition }; }
      return `<li data-type="action">${t}<div class="think think--action">
        <div class="think__k">${esc(title)} <small>${esc(x.status)}${x.attempts > 1 ? ` · ${x.attempts} attempts` : ''}</small></div>
        ${kv(body)}${x.summary ? `<p>${esc(x.summary)}</p>` : ''}${x.error ? `<p class="fail">${esc(x.error)}</p>` : ''}</div></li>`;
    }
    return '';
  }

  /* ---------- grader ---------- */
  function renderGrader() {
    const ev = RUN.eval;
    if (!ev) { $('#grader').innerHTML = '<p class="sub">No /dev/evaluate result for this run.</p>'; return; }
    const res = ev.results || [];
    $('#grader-title').textContent = `Grader results: ${res.filter((r) => r.pass).length} of ${res.length} passed`;
    $('#grader-sub').textContent = `/dev/evaluate on ${ev.agent_version}, ${(ev.evaluated_at || '').replace('T', ' ').slice(0, 16)} UTC`;
    const name = Object.fromEntries(RUN.leads.map((l) => [l.id, l.name]));
    $('#grader').innerHTML = `<table><thead><tr><th>Scenario</th><th>What it checks</th><th>Lead</th><th>Checks</th><th>Result</th></tr></thead><tbody>${res.map((r) => `<tr>
      <td><code>${esc(r.scenario)}</code></td>
      <td>${esc(r.assertion.replace(/_/g, ' '))}<br><span class="sub">${esc(r.dimension)}</span></td>
      <td><a href="#${esc(r.lead_id)}">${esc(name[r.lead_id] || r.lead_id)}</a></td>
      <td><ul class="checks">${(r.checks || []).map((c) => `<li>${c.pass ? '✓' : '✗'} ${esc(c.name)}: ${esc(JSON.stringify(c.actual))}</li>`).join('')}</ul></td>
      <td class="${r.pass ? 'pass' : 'fail'}">${r.pass ? 'Pass' : 'Fail'} · ${esc(r.score)}</td></tr>`).join('')}</tbody></table>`;
  }

  /* ---------- routing and events ---------- */
  function route() {
    const h = decodeURIComponent(location.hash.slice(1)) || 'overview';
    const view = h.startsWith('lead_') ? 'leads' : ['overview', 'leads', 'grader'].includes(h) ? h : 'overview';
    document.querySelectorAll('.view').forEach((v) => { v.hidden = v.id !== `view-${view}`; });
    document.querySelectorAll('.tabs a').forEach((a) => { if (a.dataset.view === view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    if (!RUN) return;
    if (h.startsWith('lead_')) openLead(h);
    else if (view === 'leads' && !current && RUN.leads.length) {
      const first = RUN.leads.find((l) => l.status === 'booked') || RUN.leads[0];
      history.replaceState(null, '', `#${first.id}`); openLead(first.id);
    }
  }

  document.addEventListener('click', (e) => {
    const f = e.target.closest('[data-f]');
    if (f) { filter = f.dataset.f; renderList(); return; }
    const s = e.target.closest('[data-show]');
    if (s) { show[s.dataset.show] = !show[s.dataset.show]; s.setAttribute('aria-pressed', show[s.dataset.show]); applyShow(); }
  });
  $('#q').addEventListener('input', (e) => { query = e.target.value; renderList(); });
  window.addEventListener('hashchange', route);

  const tip = $('#tip');
  document.addEventListener('pointermove', (e) => {
    const el = e.target.closest('[data-tip]');
    if (!el) { tip.hidden = true; return; }
    tip.textContent = el.dataset.tip; tip.hidden = false;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = e.clientY + 16 + 'px';
  });

  load(true).then(route);
  setInterval(() => load(false), 30000);
})();
