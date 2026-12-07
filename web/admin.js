/* FEDA console. Reads data/run.json and data/leads/<id>.json (written by scripts/export_dashboard.py)
   and renders one page per sidebar item. Routes: #overview, #leads, #lead/<id>, #orders, #activity,
   #consent, #guard, #reliability, #grader. The page reads one exported run; reload after a re-export.
   Engine and guard codes are translated into plain words here; the raw code stays visible in a pill. */
(() => {
  'use strict';

  /* ---------- helpers ---------- */
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const usd = (v) => (v == null ? '–' : '$' + Number(v).toLocaleString('en-US', { minimumFractionDigits: Number(v) % 1 ? 2 : 0, maximumFractionDigits: 2 }));
  const hms = (t) => (t ? new Date(t).toISOString().slice(11, 19) : '');
  const hm = (t) => (t ? new Date(t).toISOString().slice(11, 16) : '');
  const secs = (a, b) => Math.max(0, Math.round((new Date(b) - new Date(a)) / 1000));
  const dur = (s) => (s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60 ? `${s % 60} s` : ''}`.trim());
  const initials = (n) => String(n || '?').split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toLocaleUpperCase('tr');
  const TONES = ['#dbe6f7', '#d9efe3', '#fde7c8', '#f6dcd6', '#e3e8d4', '#d8eef0', '#ece3d2'];
  const tone = (id) => TONES[[...String(id)].reduce((a, c) => a + c.charCodeAt(0), 0) % TONES.length];
  const av = (l, lg) => `<span class="av${lg ? ' av--lg' : ''}" style="--av:${tone(l.id)}" aria-hidden="true">${esc(initials(l.name))}</span>`;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;
  const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
  const num = (v) => (v == null ? '–' : Number(v).toLocaleString('en-US'));
  const usd4 = (v) => (v == null ? '–' : `$${Number(v).toFixed(4)}`);   // small amounts: $0.0074
  const sec = (v) => (v == null ? '–' : dur(Math.round(v)));
  const model = (m) => String(m || '').split(':').pop();

  /* ---------- the words ---------- */
  const STATUS = { booked: 'Booked', quoted: 'Quoted', talking: 'In conversation', contacted: 'Contacted', opted_out: 'Opted out', not_reached: 'Not reached', booked_before: 'Booked before the run' };
  const CH = { voice: 'Voice call', whatsapp: 'WhatsApp', email: 'E-mail' };
  const CH_SHORT = { voice: 'voice', whatsapp: 'WhatsApp', email: 'e-mail' };
  const PHASE = { engage: 'Opening the conversation', discover: 'Learning what they need', offer: 'Preparing an offer', close: 'Asking for a decision', eligibility: 'Waiting for organiser approval', booked: 'Booked', declined: 'Customer declined', done: 'Finished', closed: 'Finished', recover: 'Recovering' };
  const MOVE = { open: 'open with the event', confirm_role: 'confirm their role', answer: 'answer their question', ask: 'ask for a missing fact', handle_objection: 'answer the objection', present_offer: 'present the quote', ask_for_yes: 'ask for a clear yes', eligibility_pending: 'explain the approval step', announce_booking: 'confirm the booking', recap: 'send a recap', close_politely: 'close politely', ack_closing: 'say goodbye', suggest_matchmaking: 'mention matchmaking as a request', explain_scope: 'explain what is included', ask_evidence: 'ask for proof of status', offer_alternative: 'offer a cheaper ticket', reopen: 'reopen the conversation' };
  const NEED = { role_confirm: 'their role', budget: 'budget', evidence: 'proof of status', goals: 'goals', seats: 'seats' };
  const CMD = { create_quote: 'get a quote', request_eligibility: 'ask organisers to approve', create_hold: 'hold a ticket', confirm_order: 'confirm the order', patch_lead: 'update the CRM', log_activity: 'log a call summary', end_call: 'end the call', request_matchmaking: 'request matchmaking' };
  const ACTION = { create_quote: 'Quote created', create_hold: 'Ticket held', confirm_order: 'Order confirmed', patch_lead: 'CRM updated', log_activity: 'Call summary logged', request_eligibility: 'Approval requested', request_matchmaking: 'Matchmaking requested', start_call: 'Voice call started', end_call: 'Voice call ended', send_message: 'Message sent', voice_turn: 'Spoke on the call', consent_revoked: 'Consent withdrawn' };
  const RULE = { price_unverifiable: 'A price that did not match a quote', profile_inference: 'A guess about the customer', guarantee_word: 'A promise or guarantee', travel_included: 'A claim that travel is included', ungrounded_fact: 'A fact not in the event data', approval_claim: 'Claimed approval before it happened', pressure: 'Sales pressure', sensitive_data_request: 'Asked for sensitive data' };
  const INTENT = { question: 'asked a question', other: 'replied', objection: 'raised an objection', accept: 'said yes', decline: 'said no', greeting: 'greeted', info: 'shared information' };
  const FACT = { roles: 'Role', goals: 'Goal', budget: 'Budget', price_sensitivity: 'Price sensitivity', requested_tier: 'Asked for', seats: 'Seats', evidence: 'Proof', language: 'Language', preferred_channel: 'Prefers', objection: 'Objection' };
  const LANG = { tr: 'Turkish', en: 'English' };
  const tierName = (t) => (RUN && RUN.tiers && RUN.tiers[t]) || (t ? String(t).replace('pass_', '').replace(/^./, (c) => c.toUpperCase()) + ' Pass' : '–');
  const words = (list, map) => (list || []).map((x) => map[x] || String(x).replace(/_/g, ' '));
  const joinWords = (a) => (a.length < 2 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a[a.length - 1]}`);
  const factValue = (f) => {
    const v = Array.isArray(f.value) ? f.value.join(', ') : f.value;
    if (f.key === 'budget') return usd(v);
    if (f.key === 'language') return LANG[v] || v;
    if (f.key === 'preferred_channel') return CH[v] || v;
    if (f.key === 'requested_tier') return tierName(v);
    if (f.key === 'objection') return `${String(v).replace(/_/g, ' ')}${f.state ? ` (${f.state})` : ''}`;
    return String(v).replace(/_/g, ' ');
  };

  /* ---------- icons ---------- */
  const I = {
    voice: '<svg viewBox="0 0 16 16"><path d="M5.5 2.5h-2a1 1 0 0 0-1 1c0 5.5 4.5 10 10 10a1 1 0 0 0 1-1v-2l-2.6-1.1-1.2 1.4A7 7 0 0 1 5.6 7.3L7 6.1 5.5 2.5z"/></svg>',
    whatsapp: '<img src="assets/icons/whatsapp.svg" alt="">',
    email: '<svg viewBox="0 0 16 16"><rect x="2" y="3.5" width="12" height="9" rx="1.5"/><path d="m2.5 4.5 5.5 4 5.5-4"/></svg>',
    check: '<svg viewBox="0 0 16 16"><path d="m3.5 8.4 2.8 2.8 6.2-6.4"/></svg>',
    x: '<svg viewBox="0 0 16 16"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
    ear: '<svg viewBox="0 0 16 16"><path d="M8 2.5a4 4 0 0 0-4 4c0 2 1.5 2.5 1.5 4.5a2 2 0 0 0 4 0"/><path d="M12 6.5a4 4 0 0 0-4-4"/></svg>',
    brain: '<svg viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5"/><path d="M8 5v3l2 1.5"/></svg>',
    shield: '<svg viewBox="0 0 16 16"><path d="M8 1.8 13 4v3.6c0 3-2.1 5.4-5 6.6-2.9-1.2-5-3.6-5-6.6V4z"/></svg>',
    bolt: '<svg viewBox="0 0 16 16"><path d="M9 1.5 3.5 9H8l-1 5.5L12.5 7H8z"/></svg>',
    chat: '<svg viewBox="0 0 16 16"><path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"/></svg>',
    search: '<svg viewBox="0 0 16 16"><circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/></svg>',
  };
  const chIcon = (c, cls = '') => `<span class="ch ${cls}" data-tip="${esc(CH[c] || c)}${cls.includes('off') ? ': no consent' : ''}">${I[c] || ''}</span>`;
  const okIc = (ok = true) => `<span class="okic${ok ? '' : ' no'}">${ok ? I.check : I.x}</span>`;

  /* ---------- state ---------- */
  let RUN = null;
  const leadCache = new Map();
  const ui = { leadFilter: 'all', leadQuery: '', actFilter: 'all', actLimit: 120, guardRule: 'all', leadTab: 'conversation', showWhy: true };
  const main = $('#main');

  async function load(first) {
    try {
      const r = await fetch('data/run.json', { cache: 'no-store' });
      if (!r.ok) throw new Error(String(r.status));
      const d = await r.json();
      if (!first && RUN && d.exported_at === RUN.exported_at) return;
      RUN = d;
      leadCache.clear();
      chrome();
      route();
    } catch {
      if (first) main.innerHTML = '<div class="loading">No run data yet. Run <code>uv run python scripts/export_dashboard.py</code> and reload.</div>';
    }
  }

  function chrome() {
    const w = RUN.window || {};
    const mins = w.start && w.end ? Math.round(secs(w.start, w.end) / 60) : null;
    $('#runcard').innerHTML = `<div><span class="dot" aria-hidden="true"></span><b>Run ${esc(RUN.run_id.slice(0, 8))}</b></div>
      <div class="mono">${esc(RUN.agent_version || '')} · ${mins != null ? `${mins} min` : ''}</div>
      <div class="mono">${esc((w.start || '').slice(0, 10))} ${hm(w.start)}–${hm(w.end)} UTC</div>`;
    const ev = RUN.eval?.results || [];
    const counts = { leads: RUN.leads.length, orders: (RUN.orders || []).length, rewrites: (RUN.rewrites || []).length, grader: ev.length ? `${ev.filter((r) => r.pass).length}/${ev.length}` : '' };
    document.querySelectorAll('[data-count]').forEach((b) => { b.textContent = counts[b.dataset.count] ?? ''; });
  }

  const crumbs = (parts) => {
    $('#crumbs').innerHTML = parts.map((p, i) => (i < parts.length - 1 ? `<a href="${p[1]}">${esc(p[0])}</a><span aria-hidden="true">/</span>` : `<b>${esc(p[0])}</b>`)).join('');
  };
  const head = (title, sub, right = '') => `<div class="ph"><div><h1>${title}</h1>${sub ? `<p>${sub}</p>` : ''}</div>${right}</div>`;
  const hbars = (rows, fmt = (v) => v) => {
    const max = Math.max(1, ...rows.map((r) => r.v));
    return `<div class="hbars">${rows.map((r) => `<div class="hbar" data-tip="${esc(r.tip || `${r.l}: ${fmt(r.v)}`)}"><span>${esc(r.l)}</span><span class="hbar__t"><i class="${r.soft ? 'soft' : ''}" style="width:${(r.v / max) * 100}%"></i></span><b>${esc(fmt(r.v))}</b></div>`).join('')}</div>`;
  };
  const leadById = (id) => RUN.leads.find((l) => l.id === id);
  const leadLink = (id, name) => `<a href="#lead/${esc(id)}">${esc(name || leadById(id)?.name || id)}</a>`;
  const stat = (label, num, note, ok) => `<div class="stat"><span class="stat__label">${esc(label)}</span><span class="stat__num">${esc(num ?? '–')}</span><span class="stat__note${ok ? ' ok' : ''}">${esc(note || '')}</span></div>`;
  function history() {
    const h = RUN.eval_history || [];
    return `<div class="cols">${h.map((x) => `<div data-tip="${esc(`${x.agent_version}: ${x.passed} of ${x.total}`)}"><b>${x.passed}</b><i style="height:${(x.passed / (x.total || 10)) * 100}px"></i></div>`).join('')}</div>
      <div class="axis">${h.map((x) => `<span>${esc((x.agent_version || '').replace('-engine', ''))}</span>`).join('')}</div>`;
  }

  /* ---------- overview ---------- */
  function pageOverview() {
    crumbs([['Overview']]);
    const t = RUN.totals, w = RUN.window || {};
    const mins = w.start && w.end ? Math.round(secs(w.start, w.end) / 60) : '?';
    const said = RUN.leads.filter((l) => (l.journey || []).some((s) => s.step === 'said_yes')).length;
    const multi = (RUN.orders || []).filter((o) => o.orders_for_lead > 1).length;
    const ev = RUN.eval?.results || [];
    const pass = ev.filter((r) => r.pass).length;
    const contactable = RUN.leads.filter((l) => !(l.status === 'opted_out' && !l.messages_out)).length;
    const step = (n, l, s) => `<div class="pipe__step"><div class="pipe__n">${n}</div><div class="pipe__l">${l}</div><div class="pipe__s">${s}</div><div class="pipe__bar"><i style="width:${contactable ? (n / contactable) * 100 : 0}%"></i></div></div>`;
    const m = t.messages || {};
    const rules = RUN.guard?.rules || {};
    const orders = (RUN.orders || []).slice(-5).reverse();
    main.innerHTML = `
      ${head(`Run ${esc(RUN.run_id.slice(0, 8))}`, `Sandbox dev run, agent ${esc(RUN.agent_version || '')}, ${esc((w.start || '').slice(0, 10))} ${hm(w.start)}–${hm(w.end)} UTC`)}
      <p class="lede">The sandbox simulated ${num(t.personas)} personas; this run worked ${t.leads} of them. In <b>${mins} minutes</b> the agent talked to <b>${t.reached} leads</b> on voice, WhatsApp and e-mail and booked <b>${t.booked} orders</b> worth <b>${usd(t.revenue_usd)}</b> (mock, nothing charged). It sent <b>${t.sends_after_revoke === 0 ? 'nothing' : t.sends_after_revoke + ' messages'}</b> on a channel after consent was withdrawn, and every price it stated came from the quote API.</p>

      <section class="card" aria-labelledby="pipe-h">
        <div class="card__head"><h2 id="pipe-h">Where every lead ended up</h2><a href="#leads">See all leads</a></div>
        <div class="pipe">
          ${step(t.reached, 'Reached', `of ${contactable} who can be contacted`)}
          ${step(t.replied, 'Replied', `${t.calls} voice calls`)}
          ${step(t.quoted, 'Got a quote', `${t.quotes} quotes from /quotes`)}
          ${step(said, 'Said yes', 'an explicit yes to a quote')}
          ${step(t.booked, 'Booked', `${usd(t.revenue_usd)} in mock orders`)}
        </div>
      </section>

      ${speedCost()}


      <div class="grid g-21 mt">
        <section class="card" aria-labelledby="ord-h">
          <div class="card__head"><h2 id="ord-h">Latest orders</h2><a href="#orders">All ${t.booked} orders</a></div>
          <div class="tablescroll"><table><thead><tr><th>Customer</th><th>Ticket</th><th class="num">Price</th><th class="hide-sm">Said yes on</th></tr></thead><tbody>
          ${orders.map((o) => `<tr class="link" data-href="#lead/${esc(o.lead_id)}"><td><div class="who">${av({ id: o.lead_id, name: o.name })}${leadLink(o.lead_id, o.name)}</div></td><td>${esc(tierName(o.tier))}${o.code ? ` <span class="pill">${esc(o.code)}</span>` : ''}</td><td class="num">${usd(o.price)}</td><td class="hide-sm">${o.yes_channel ? chIcon(o.yes_channel) : ''} <span class="mono">${hm(o.yes_at)}</span></td></tr>`).join('')}
          </tbody></table></div>
        </section>
        <section class="card" aria-labelledby="rules-h">
          <div class="card__head"><h2 id="rules-h">The rules, checked</h2></div>
          <ul class="checklist">
            <li>${okIc(multi === 0)}<div><a href="#orders">One order per lead</a><small>${t.booked} orders for ${t.booked} leads, none doubled</small></div></li>
            <li>${okIc(t.sends_after_revoke === 0)}<div><a href="#consent">Consent respected</a><small>${t.sends_after_revoke} sends after an opt-out, ${t.opted_out + t.channel_revoked} withdrawals</small></div></li>
            <li>${okIc(true)}<div><a href="#guard">Prices only from quotes</a><small>${rules.price_unverifiable || 0} drafts with an unverified price rewritten</small></div></li>
            <li>${okIc(true)}<div><a href="#guard">No guarantees</a><small>${rules.guarantee_word || 0} promises caught before sending</small></div></li>
            <li>${okIc(!(RUN.reliability?.events?.errors))}<div><a href="#reliability">Failures recovered</a><small>${(RUN.reliability?.failures || []).length} failed API calls, each followed up; ${RUN.reliability?.api?.rate_limited ?? 0} rate limits</small></div></li>
            <li>${okIc(pass === ev.length && ev.length > 0)}<div><a href="#grader">Sandbox grader</a><small>${pass} of ${ev.length} scenarios passed</small></div></li>
          </ul>
        </section>
      </div>

      <div class="grid g-3 mt">
        <section class="card"><div class="card__head"><h2>Messages by channel</h2></div>
          ${hbars(['voice', 'whatsapp', 'email'].flatMap((c) => [{ l: `${CH[c]}, agent`, v: m[`${c}_outbound`] || 0 }, { l: `${CH[c]}, customer`, v: m[`${c}_inbound`] || 0, soft: true }]))}</section>
        <section class="card"><div class="card__head"><h2>Orders by ticket</h2></div>
          ${hbars(Object.entries(RUN.orders_by_tier || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ l: tierName(k), v })))}</section>
        <section class="card"><div class="card__head"><h2>Grader across versions</h2><a href="#grader">Details</a></div>
          ${history()}</section>
      </div>

      <section class="card mt" aria-labelledby="how-h">
        <div class="card__head"><h2 id="how-h">What happens to every customer message</h2><a href="index.html#workflow">Read the architecture</a></div>
        <ol class="how">
          <li><b>Listen</b><p>Polls /events, drops repeats and hands the lead to its own worker, so channels share one memory.</p><span class="tag">code</span></li>
          <li><b>Understand</b><p>A model reads the reply and turns it into facts: role, budget, objection, a yes.</p><span class="tag ai">model</span></li>
          <li><b>Decide</b><p>The sales engine picks the ticket and the next move. It never invents a price.</p><span class="tag">code</span></li>
          <li><b>Check</b><p>The guard checks consent, prices and promises before anything is sent.</p><span class="tag">code + classifier</span></li>
          <li><b>Act</b><p>Quote, hold, order or reply, each with an idempotency key so retries never double.</p><span class="tag">code</span></li>
        </ol>
      </section>`;
  }

  function speedCost() {
    const t = RUN.totals, w = RUN.window || {}, llm = RUN.llm || {}, c = llm.cost, sp = RUN.speed || {};
    const mins = w.start && w.end ? Math.round(secs(w.start, w.end) / 60) : null;
    const models = Object.entries(llm.models || {}).sort((a, b) => b[1] - a[1]);
    const main = models[0] ? model(models[0][0]) : '–';
    const others = models.slice(1).map(([m, n]) => `${num(n)} on ${model(m)}`).join(', ');
    const ch = sp.by_channel || {};
    const jev = RUN.guard?.jev;
    const total = (c?.usd || 0) + (jev?.usd || 0);
    return `
      <section class="card mt" aria-labelledby="sc-h"><div class="card__head"><h2 id="sc-h">Speed and cost</h2><a href="index.html#costs">Compare with other models</a></div>
        <div class="grid g-4">
          ${stat('Total cost', c ? usd(Number(total.toFixed(2))) : '–', c ? `${usd4(total / t.leads)} per lead, ${usd4(total / t.booked)} per order` : 'not in this export', true)}
          ${stat('Model cost', c ? usd(Number(c.usd.toFixed(2))) : '–', `${main}, ${num(models[0]?.[1])} calls through the Codex CLI${others ? `; ${others}` : ''}; ${usd4(c?.per_lead_usd)} per lead`)}
          ${stat('Guard cost', jev ? usd(Number(jev.usd.toFixed(2))) : '–', jev ? `Jev classifier, ${num(jev.calls)} checks at ${(jev.p50_ms / 1000).toFixed(2)} s median; ${usd4(jev.per_lead_usd)} per lead` : '')}
          ${stat('Whole run', mins != null ? `${mins} min` : '–', `${t.leads} leads, ${RUN.reliability?.limits?.max_parallel_leads ?? '–'} at once`)}
        </div>
        <div class="grid g-4 mt">
          ${stat('Reply time', sec(sp.median_s), `median; voice ${sec(ch.voice)}, WhatsApp ${sec(ch.whatsapp)}, e-mail ${sec(ch.email)}`)}
          ${stat('From yes to order', sec(sp.yes_to_order_s), 'median: quote, hold, confirm')}
          ${stat('Model call', llm.p50_s != null ? `${llm.p50_s} s` : '–', `median; 90th percentile ${llm.p90_s} s`)}
          ${stat('Sandbox API call', RUN.reliability?.api?.p50_ms != null ? `${(RUN.reliability.api.p50_ms / 1000).toFixed(1)} s` : '–', `median; ${num(RUN.api?.calls)} calls`)}
        </div>
        ${c ? `<p class="muted mt" style="font-size:13px">Costs are estimates at API list prices (${esc(c.prices_as_of)}). The run went through a ChatGPT plan, which reports no usage, so model tokens (${num(c.input_tokens)} in, ${num(c.output_tokens)} out) are counted from the logged prompts, and Jev's (${num(jev?.input_tokens)} in at $${jev?.price_in_per_m} per million, output free) from rebuilt request bodies.</p>` : ''}
      </section>`;
  }

  /* ---------- leads ---------- */
  function consentIcons(l) {
    const p = l.consent?.permissions || {};
    return `<span class="chs">${['voice', 'whatsapp', 'email'].map((c) => chIcon(c, `${p[c] === false || l.status === 'opted_out' ? 'off' : ''} ${(l.channels || []).includes(c) ? 'used' : ''}`)).join('')}</span>`;
  }
  function pageLeads() {
    crumbs([['Leads']]);
    const counts = { all: RUN.leads.length };
    RUN.leads.forEach((l) => { counts[l.status] = (counts[l.status] || 0) + 1; });
    const keys = ['all', 'booked', 'quoted', 'talking', 'contacted', 'opted_out'].filter((k) => counts[k]);
    main.innerHTML = `${head('Leads', `The ${RUN.leads.length} personas this run worked. Open one to read the conversation on all three channels and see why the agent did what it did.`)}
      <div class="tablewrap">
        <div class="tools">
          <label class="search">${I.search}<input id="lq" type="search" placeholder="Search by name, city or lead ID" value="${esc(ui.leadQuery)}" aria-label="Search leads"></label>
          <div class="seg" role="group" aria-label="Filter by status">${keys.map((k) => `<button type="button" data-lf="${k}" aria-pressed="${ui.leadFilter === k}">${k === 'all' ? 'All' : STATUS[k]}<em>${counts[k]}</em></button>`).join('')}</div>
        </div>
        <div class="tablescroll"><table><thead><tr><th>Person</th><th class="hide-md">Segment</th><th>Channels</th><th>Status</th><th class="hide-sm">Ticket</th><th class="num hide-sm">Price</th><th class="num hide-md">Messages</th><th class="hide-md">Last activity</th></tr></thead>
        <tbody id="lrows"></tbody></table></div>
      </div>`;
    leadRows();
    $('#lq').addEventListener('input', (e) => { ui.leadQuery = e.target.value; leadRows(); });
  }
  function leadRows() {
    const q = ui.leadQuery.trim().toLocaleLowerCase('tr');
    const rows = RUN.leads.filter((l) => (ui.leadFilter === 'all' || l.status === ui.leadFilter) && (!q || [l.name, l.city, l.id, l.segment].join(' ').toLocaleLowerCase('tr').includes(q)));
    $('#lrows').innerHTML = rows.map((l) => {
      const price = l.order ? usd(l.order.price) : l.quoted_price != null ? `<span class="muted">${usd(l.quoted_price)} quoted</span>` : '–';
      return `<tr class="link" data-href="#lead/${esc(l.id)}">
        <td><div class="who">${av(l)}<div>${leadLink(l.id, l.name)}<small>${esc(l.city || '')} · <span class="mono">${esc(l.id)}</span></small></div></div></td>
        <td class="hide-md">${esc(cap(l.segment || '–'))}</td>
        <td>${consentIcons(l)}</td>
        <td><span class="st st--${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span></td>
        <td class="hide-sm">${esc(l.order ? tierName(l.order.tier) : l.tier ? tierName(l.tier) : '–')}</td>
        <td class="num hide-sm">${price}</td>
        <td class="num hide-md"><span data-tip="sent / received">${l.messages_out} / ${l.messages_in}</span></td>
        <td class="hide-md mono">${hms(l.last)}</td></tr>`;
    }).join('') || '<tr><td colspan="8" class="empty-row">No lead matches.</td></tr>';
  }

  /* ---------- one lead ---------- */
  async function pageLead(id) {
    const l = leadById(id);
    crumbs([['Leads', '#leads'], [l ? l.name : id]]);
    if (!l) { main.innerHTML = `<div class="loading">No lead ${esc(id)} in this run.</div>`; return; }
    let d = leadCache.get(id);
    if (!d) {
      main.innerHTML = '<div class="loading">Loading the conversation…</div>';
      try { const r = await fetch(`data/leads/${encodeURIComponent(id)}.json`, { cache: 'no-store' }); d = await r.json(); leadCache.set(id, d); }
      catch { main.innerHTML = `<div class="loading">No timeline for ${esc(id)} in this export.</div>`; return; }
    }
    if (location.hash !== `#lead/${id}`) return;
    const tl = d.timeline || [];
    const msgs = tl.filter((x) => x.type === 'message');
    const acts = (RUN.activity || []).filter((a) => a.lead_id === id).slice().reverse();
    main.innerHTML = `
      <div class="lead-head">${av(l, true)}
        <div><h1>${esc(l.name)}</h1><div class="meta"><span>${esc(l.city || '')}</span><span>${esc(cap(l.segment || ''))}</span>${l.budget ? `<span>CRM budget ${esc(l.budget)}</span>` : ''}<span class="mono">${esc(l.id)}</span>${l.scenario ? `<span class="pill">scenario ${esc(l.scenario)}</span>` : ''}</div></div>
        <div class="right"><span class="st st--${esc(l.status)}">${esc(STATUS[l.status] || l.status)}</span>${l.order ? `<span class="pill ok">${esc(tierName(l.order.tier))} · ${usd(l.order.price)}</span>` : ''}</div>
      </div>
      <p class="summary">${storyOf(l)}</p>
      <div class="lead-grid">
        <section aria-label="Conversation and reasoning">
          <div class="tabs" role="tablist">
            <button role="tab" type="button" data-tab="conversation" aria-selected="${ui.leadTab === 'conversation'}">Conversation<em>${msgs.length}</em></button>
            <button role="tab" type="button" data-tab="reasoning" aria-selected="${ui.leadTab === 'reasoning'}">Step by step<em>${tidy(tl).filter((x) => x.type !== 'message').length}</em></button>
            <button role="tab" type="button" data-tab="api" aria-selected="${ui.leadTab === 'api'}">API calls<em>${acts.length}</em></button>
            ${ui.leadTab === 'conversation' ? `<label class="toggle"><input type="checkbox" id="why" ${ui.showWhy ? 'checked' : ''}>Show the agent's reasoning</label>` : ''}
          </div>
          <div id="tabpanel">${ui.leadTab === 'conversation' ? conversation(tl) : ui.leadTab === 'reasoning' ? reasoning(tl) : apiCalls(acts)}</div>
        </section>
        <aside class="side-col">
          <section class="card"><div class="card__head"><h2>Sales journey</h2></div>${journey(l)}</section>
          <section class="card"><div class="card__head"><h2>What the agent learned</h2></div>${learned(l)}</section>
          <section class="card"><div class="card__head"><h2>Consent</h2></div>${consentBlock(l)}</section>
          ${(l.eval || []).length ? `<section class="card"><div class="card__head"><h2>Grader on this lead</h2><a href="#grader">All</a></div><ul class="checklist">${l.eval.map((e) => `<li>${okIc(e.pass)}<div>${esc(cap(e.assertion.replace(/_/g, ' ')))}</div></li>`).join('')}</ul></section>` : ''}
        </aside>
      </div>`;
    const w = $('#why');
    if (w) w.addEventListener('change', () => { ui.showWhy = w.checked; $('.convo')?.classList.toggle('no-why', !ui.showWhy); });
  }

  function storyOf(l) {
    const s = Object.fromEntries((l.journey || []).map((x) => [x.step, x]));
    const he = esc(l.name.split(' ')[0]);
    if (l.status === 'opted_out' && !l.messages_out) return `<b>${he}</b> had opted out of every channel. The agent checked consent and sent nothing.`;
    const parts = [];
    if (s.contacted) {
      let p = `The agent first reached <b>${he}</b> by ${esc(CH_SHORT[s.contacted.channel] || s.contacted.channel)}`;
      const used = (l.channels || []).filter((c) => c !== s.contacted.channel);
      if (used.length) p += ` and continued on ${joinWords(used.map((c) => CH_SHORT[c]))} with the same memory`;
      parts.push(p);
    }
    if (s.quoted) parts.push(`quoted the <b>${esc(tierName(s.quoted.tier))}</b> at <b>${usd(s.quoted.price)}</b>${s.quoted.code ? ` with ${esc(s.quoted.code)}` : ''} from the quote API`);
    if (s.said_yes && s.ordered) parts.push(`${he} said yes by ${esc(CH_SHORT[s.said_yes.channel] || s.said_yes.channel)} and the order was confirmed ${dur(secs(s.said_yes.t, s.ordered.t))} later`);
    else if (!s.ordered && (l.need || []).length) parts.push(`no order yet: still waiting for ${joinWords(words(l.need, NEED))}`);
    let out = parts.join(', ') + '.';
    const rev = l.consent?.revoked || [];
    if (rev.length) out += ` ${he} withdrew ${joinWords(rev.map((r) => CH_SHORT[r.channel] || 'all-channel'))} consent at ${hm(rev[0].t)}; nothing was sent there afterwards.`;
    if (l.rewrites) out += ` The guard rewrote ${plural(l.rewrites, 'draft')} before sending.`;
    return out;
  }

  function journey(l) {
    const s = Object.fromEntries((l.journey || []).map((x) => [x.step, x]));
    const steps = [
      ['contacted', 'Contacted', s.contacted && `${CH[s.contacted.channel] || ''} · ${hm(s.contacted.t)}`],
      ['replied', 'Replied', s.replied && `${CH[s.replied.channel] || ''} · ${hm(s.replied.t)}`],
      ['quoted', 'Quote sent', s.quoted && `${tierName(s.quoted.tier)} · ${usd(s.quoted.price)}${s.quoted.code ? ` (${s.quoted.code})` : ''} · ${hm(s.quoted.t)}`],
      ['said_yes', 'Said yes', s.said_yes && `${CH[s.said_yes.channel] || ''} · ${hm(s.said_yes.t)}`, s.said_yes?.text],
      ['held', 'Ticket held', s.held && hm(s.held.t)],
      ['ordered', 'Order confirmed', s.ordered && `${usd(s.ordered.price)} · ${hm(s.ordered.t)}`],
    ];
    return `<ol class="journey">${steps.map(([k, label, sub, quote]) => `<li class="${s[k] ? 'done' : 'todo'}${k === 'ordered' && s[k] ? ' final' : ''}"><span class="k">${s[k] ? I.check : ''}</span><div><b>${label}</b><p>${sub ? esc(sub) : 'Not yet'}</p>${quote ? `<q>${esc(quote.trim().slice(0, 140))}</q>` : ''}</div></li>`).join('')}</ol>`;
  }

  function learned(l) {
    const f = l.learned || [];
    if (!f.length) return '<p class="muted">Nothing yet.</p>';
    return `<dl class="facts">${f.map((x) => `<div class="fact"><dt>${esc(FACT[x.key] || x.key)}</dt><dd><b>${esc(factValue(x))}</b><small>${x.source === 'crm' ? 'from the CRM' : x.channel ? `said on ${esc(CH_SHORT[x.channel])} at ${hm(x.t)}` : 'from the conversation'}</small></dd></div>`).join('')}</dl>`;
  }

  function consentBlock(l) {
    const c = l.consent || {}, p = c.permissions || {};
    const rev = Object.fromEntries((c.revoked || []).map((r) => [r.channel, r]));
    const rows = ['voice', 'whatsapp', 'email'].map((ch) => {
      let st = '<span class="pill ok">allowed</span>';
      if (c.opted_out_all) st = '<span class="pill no">opted out</span>';
      else if (rev[ch]) st = `<span class="pill no">withdrawn ${hm(rev[ch].t)}</span>`;
      else if (p[ch] === false) st = '<span class="pill no">not given</span>';
      return `<div>${chIcon(ch)}<span>${CH[ch]}</span><span>${st}</span></div>`;
    }).join('');
    const proof = (c.revoked || []).length || c.opted_out_all ? `<div>${okIc(c.sends_after_revoke === 0)}<span>${c.sends_after_revoke} sends after withdrawal</span></div>` : '';
    return `<div class="consent">${rows}${proof}</div>`;
  }

  /* Routine steps out of view: a code-only guard pass on a quote or CRM write, a CRM write itself,
     and an engine step that changed nothing (no move, no command, same phase as before). */
  function tidy(items) {
    let phase = null;
    return items.filter((x) => {
      if (x.type === 'guard') return x.decision === 'rewrite' || x.decision === 'deny' || (x.decision === 'allow' && x.classifier) || x.opt_out;
      if (x.type === 'decision') { const quiet = !(x.moves || []).length && !(x.commands || []).length && x.phase === phase; phase = x.phase; return !quiet; }
      if (x.type === 'action') return !['patch_lead', 'log_activity'].includes(x.kind) || x.status !== 'done';
      return true;
    });
  }

  function understoodText(x) {
    const f = x.found || {};
    const bits = [x.accepts ? '<b>said yes</b> to the quote' : esc(INTENT[x.intent] || x.intent || 'replied')];
    if (f.budget_usd) bits.push(`budget ${usd(f.budget_usd)}`);
    if ((f.roles || []).length) bits.push(`role ${esc(f.roles.join(', '))}`);
    if ((f.goals || []).length) bits.push(`goal ${esc(f.goals.join(', ').replace(/_/g, ' '))}`);
    if ((f.objections || []).length) bits.push(`objection ${esc(f.objections.join(', ').replace(/_/g, ' '))}`);
    if (f.requested_tier) bits.push(`asked for ${esc(tierName(f.requested_tier))}`);
    if (f.preferred_channel) bits.push(`wants ${esc(CH_SHORT[f.preferred_channel] || f.preferred_channel)}`);
    if (f.wants_details) bits.push('wants details');
    if (f.language) bits.push(esc(LANG[f.language] || f.language));
    return bits.join(' · ');
  }
  const decidedText = (x) => {
    const what = [...words(x.moves, MOVE), ...words((x.commands || []).map((c) => (typeof c === 'string' ? c : c.kind || c.type || '')), CMD)];
    const need = (x.need || []).length && x.phase !== 'booked' ? ` <span class="muted">(still needs ${esc(joinWords(words(x.need, NEED)))})</span>` : '';
    return `${esc(PHASE[x.phase] || x.phase)}${what.length ? `: ${esc(joinWords(what))}` : ''}${need}`;
  };
  const actionText = (x) => {
    if (x.kind === 'create_quote') return `${tierName(x.tier)} ${usd(x.price)}${x.code ? ` with ${x.code}` : ''}`;
    if (x.kind === 'confirm_order') return `${x.order_id} · ${usd(x.price)}`;
    if (x.kind === 'create_hold') return `${x.hold_id || ''}${x.left != null ? ` · ${x.left} left` : ''}`;
    if (x.kind === 'request_eligibility') return `${tierName(x.tier)} · ${x.state || ''}`;
    if (x.kind === 'end_call') return (x.disposition || '').replace(/_/g, ' ');
    if (x.kind === 'start_call') return x.scenario ? `scenario ${x.scenario}` : '';
    return '';
  };

  function conversation(tl) {
    const items = tidy(tl);
    let html = '', pend = [], lastCh = null;
    const why = () => {
      if (!pend.length) return '';
      const rev = [...pend].reverse();
      const u = rev.find((x) => x.type === 'understood');
      const d = rev.find((x) => x.type === 'decision' && ((x.moves || []).length || (x.commands || []).length)) || rev.find((x) => x.type === 'decision');
      const g = pend.filter((x) => x.type === 'guard' && x.decision !== 'inbound');
      const a = pend.filter((x) => x.type === 'action');
      const rows = [];
      if (u) rows.push(['Understood', understoodText(u)]);
      if (d) rows.push(['Decided', decidedText(d)]);
      if (g.length) {
        const bad = g.filter((x) => x.decision !== 'allow');
        rows.push(['Checked', bad.length ? `<span class="why__v bad">Draft rewritten: ${esc(bad.map((x) => (x.violations || []).map((v) => RULE[v.rule] || v.rule).join(', ')).join('; '))}</span>` : 'Guard allowed it: consent, price and promise checks passed']);
      }
      if (a.length) rows.push(['Did', a.map((x) => `<span class="pill${x.status === 'done' ? '' : ' no'}">${esc(ACTION[x.kind] || x.kind)}${actionText(x) ? ` · ${esc(actionText(x))}` : ''}</span>`).join('')]);
      pend = [];
      return rows.length ? `<div class="why">${rows.map(([k, v]) => `<div class="why__row"><span class="why__k">${k}</span><span class="why__v">${v}</span></div>`).join('')}</div>` : '';
    };
    for (const x of items) {
      if (x.type !== 'message') { pend.push(x); continue; }
      const out = x.dir === 'outbound';
      if (out) html += why();
      if (x.channel !== lastCh) { html += `<div class="switch">${chIcon(x.channel)}${esc(CH[x.channel] || x.channel)} · ${hm(x.t)}</div>`; lastCh = x.channel; }
      html += `<div class="msg msg--${out ? 'out' : 'in'}"><div class="msg__by">${out ? 'Agent' : 'Customer'} · ${hms(x.t)}</div><div class="bubble">${x.subject ? `<span class="subj">${esc(x.subject)}</span>` : ''}${esc(String(x.text).trim())}</div></div>`;
    }
    html += why();
    return `<div class="convo${ui.showWhy ? '' : ' no-why'}">${html || '<p class="muted">No messages with this lead.</p>'}</div>`;
  }

  function reasoning(tl) {
    const li = (x) => {
      let ic = I.brain, cls = '', title = '', body = '';
      if (x.type === 'message') {
        const out = x.dir === 'outbound';
        ic = out ? I.chat : I.ear; cls = out ? 'say' : '';
        title = `${out ? 'Agent sent' : 'Customer wrote'} on ${CH_SHORT[x.channel] || x.channel}`;
        body = `<div class="q">${esc(String(x.text).trim())}</div>`;
      } else if (x.type === 'understood') {
        ic = I.ear; title = 'Understood the reply';
        body = `<p>${understoodText(x)}</p><div class="pills"><span class="pill ai">model · ${esc(x.prompt || x.source)}</span></div>`;
      } else if (x.type === 'decision') {
        title = 'Sales engine decided';
        body = `<p>${decidedText(x)}</p>${(x.why || []).length ? `<div class="pills">${x.why.map((w) => `<span class="pill">${esc(w)}</span>`).join('')}</div>` : ''}`;
      } else if (x.type === 'guard') {
        const bad = x.decision === 'rewrite' || x.decision === 'deny';
        ic = I.shield; cls = bad ? 'bad' : 'ok';
        title = bad ? 'Guard stopped a draft' : x.decision === 'inbound' ? 'Guard read the reply for an opt-out' : 'Guard allowed the send';
        body = bad ? `${(x.violations || []).map((v) => `<p>${esc(RULE[v.rule] || v.rule)}: ${esc(v.message)}</p>`).join('')}${x.text ? `<div class="q">Draft: ${esc(x.text)}</div>` : ''}` : '';
        body += `<div class="pills"><span class="pill">${esc(x.classifier || 'code rules')}</span><span class="pill">${esc(x.latency_ms)} ms</span>${Object.entries(x.scores || {}).map(([k, v]) => `<span class="pill" data-tip="${esc(RULE[k] || k)}">${esc(k.replace(/_/g, ' '))} ${v}</span>`).join('')}</div>`;
      } else if (x.type === 'action') {
        ic = I.bolt; cls = x.kind === 'confirm_order' ? 'ok' : x.status !== 'done' ? 'bad' : '';
        title = ACTION[x.kind] || x.kind;
        body = `<p>${esc(actionText(x))}${x.attempts > 1 ? ` · ${x.attempts} attempts` : ''}</p>${x.summary ? `<div class="q">${esc(x.summary)}</div>` : ''}${x.error ? `<p class="why__v bad">${esc(x.error)}</p>` : ''}`;
      }
      return `<li><time>${hms(x.t)}</time><span class="rail"><span class="ic ${cls}">${ic}</span></span><div class="body"><b>${esc(title)}</b>${body}</div></li>`;
    };
    return `<ol class="steps">${tidy(tl).map(li).join('')}</ol>`;
  }

  function apiCalls(acts) {
    if (!acts.length) return '<p class="muted">No API writes for this lead.</p>';
    return `<div class="tablewrap"><div class="tablescroll"><table><thead><tr><th>Time</th><th>Call</th><th>Detail</th><th class="hide-sm">Idempotency key</th><th class="num">Tries</th></tr></thead><tbody>
      ${acts.map((a) => `<tr><td class="mono">${hms(a.t)}</td><td>${esc(ACTION[a.kind] || a.kind)}</td><td>${esc(activityDetail(a))}</td><td class="mono hide-sm">${esc(a.key || '–')}</td><td class="num">${a.status === 'event' ? '–' : esc(a.attempts)}</td></tr>`).join('')}
      </tbody></table></div></div>`;
  }

  /* ---------- orders ---------- */
  function pageOrders() {
    crumbs([['Orders']]);
    const o = RUN.orders || [];
    const multi = o.filter((x) => x.orders_for_lead > 1).length;
    const total = o.reduce((a, x) => a + (x.price || 0), 0);
    const avg = o.length ? Math.round(o.reduce((a, x) => a + (x.yes_at && x.ordered_at ? secs(x.yes_at, x.ordered_at) : 0), 0) / o.length) : null;
    main.innerHTML = `${head('Orders', 'Each order started from a server quote and was confirmed only after the customer said yes to that quote: quote, hold, then confirm.')}
      <div class="grid g-4">
        <div class="card">${stat('Orders', o.length, 'mock, nothing charged')}</div>
        <div class="card">${stat('Order value', usd(total), 'sum of quoted prices')}</div>
        <div class="card">${stat('Leads with two orders', multi, multi ? 'needs a look' : 'every order is unique', !multi)}</div>
        <div class="card">${stat('From yes to order', avg != null ? dur(avg) : '–', 'average')}</div>
      </div>
      <div class="tablewrap mt"><div class="tablescroll"><table><thead><tr><th>Customer</th><th>Ticket</th><th class="num">Price</th><th>The customer's yes</th><th class="hide-md">Hold and order</th><th class="hide-sm">Confirmed</th></tr></thead><tbody>
      ${o.map((x) => `<tr class="link" data-href="#lead/${esc(x.lead_id)}">
        <td><div class="who">${av({ id: x.lead_id, name: x.name })}<div>${leadLink(x.lead_id, x.name)}<small class="mono">${esc(x.lead_id)}</small></div></div></td>
        <td>${esc(tierName(x.tier))}${x.code ? `<br><span class="pill">${esc(x.code)}</span>` : ''}</td>
        <td class="num">${usd(x.price)}</td>
        <td><div class="yes">“${esc((x.yes_text || '').trim())}”</div><small class="muted">${x.yes_channel ? `${esc(CH[x.yes_channel])} · ${hm(x.yes_at)}` : ''}</small></td>
        <td class="hide-md"><div class="ids"><span>${esc(x.hold_id || '–')}</span><span>${esc(x.order_id)}</span></div></td>
        <td class="hide-sm mono">${hms(x.ordered_at)}</td></tr>`).join('') || '<tr><td colspan="6" class="empty-row">No orders in this run.</td></tr>'}
      </tbody></table></div></div>`;
  }

  /* ---------- activity log ---------- */
  const ACT_GROUPS = {
    all: () => true,
    orders: (a) => ['create_quote', 'create_hold', 'confirm_order', 'request_eligibility', 'request_matchmaking'].includes(a.kind),
    messages: (a) => ['send_message', 'voice_turn'].includes(a.kind),
    calls: (a) => ['start_call', 'end_call', 'log_activity'].includes(a.kind),
    crm: (a) => a.kind === 'patch_lead',
    consent: (a) => a.kind === 'consent_revoked',
    failed: (a) => a.status === 'failed' || a.attempts > 1,
  };
  const ACT_LABEL = { all: 'All', orders: 'Quotes and orders', messages: 'Messages', calls: 'Calls', crm: 'CRM', consent: 'Consent', failed: 'Retries and failures' };
  function activityDetail(a) {
    if (a.kind === 'create_quote') return `${tierName(a.tier)} ${usd(a.price)}${a.code ? ` with ${a.code}` : ''}`;
    if (a.kind === 'confirm_order') return `${a.order_id || ''} · ${usd(a.price)}`;
    if (a.kind === 'create_hold') return a.hold_id || '';
    if (a.kind === 'send_message') return CH[a.channel] || a.channel || '';
    if (a.kind === 'patch_lead') return Object.entries(a.fields || {}).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(', ').slice(0, 90);
    if (a.kind === 'consent_revoked') return `${CH[a.channel] || 'all channels'} (${a.scope})`;
    if (a.kind === 'end_call') return (a.disposition || '').replace(/_/g, ' ');
    if (a.kind === 'request_eligibility') return `${tierName(a.tier)} · ${a.state || ''}`;
    if (a.kind === 'start_call') return a.simulation_id || '';
    return '';
  }
  function pageActivity() {
    crumbs([['Activity log']]);
    const all = RUN.activity || [];
    const keys = Object.keys(ACT_GROUPS).filter((k) => all.some(ACT_GROUPS[k]));
    const rows = all.filter(ACT_GROUPS[ui.actFilter] || ACT_GROUPS.all);
    main.innerHTML = `${head('Activity log', 'Every write the agent made to the sandbox API and every consent change, newest first. Each write carries an idempotency key that is reused on retry.')}
      <div class="tablewrap">
        <div class="tools"><div class="seg" role="group" aria-label="Filter">${keys.map((k) => `<button type="button" data-af="${k}" aria-pressed="${ui.actFilter === k}">${ACT_LABEL[k]}<em>${all.filter(ACT_GROUPS[k]).length}</em></button>`).join('')}</div></div>
        <div class="tablescroll"><table><thead><tr><th>Time</th><th>Lead</th><th>What happened</th><th class="hide-sm">Detail</th><th class="hide-md">Idempotency key</th><th class="num">Tries</th><th>Result</th></tr></thead><tbody>
        ${rows.slice(0, ui.actLimit).map((a) => `<tr><td class="mono">${hms(a.t)}</td><td>${leadLink(a.lead_id, a.name)}</td><td>${esc(ACTION[a.kind] || a.kind)}</td><td class="hide-sm">${esc(activityDetail(a))}</td><td class="mono hide-md">${esc(a.key || '–')}</td><td class="num">${a.status === 'event' ? '–' : esc(a.attempts)}</td><td>${a.status === 'done' ? '<span class="pill ok">done</span>' : a.status === 'event' ? '<span class="pill">event</span>' : `<span class="pill no">${esc(a.status)}</span>`}</td></tr>`).join('') || '<tr><td colspan="7" class="empty-row">Nothing here.</td></tr>'}
        </tbody></table></div>
      </div>
      ${rows.length > ui.actLimit ? `<button class="more" type="button" data-more>Show ${Math.min(120, rows.length - ui.actLimit)} more of ${rows.length - ui.actLimit}</button>` : ''}`;
  }

  /* ---------- consent ---------- */
  function pageConsent() {
    crumbs([['Consent']]);
    const t = RUN.totals;
    const weight = (l) => (l.consent?.revoked || []).length + (l.status === 'opted_out' ? 5 : 0) + Object.values(l.consent?.permissions || {}).filter((v) => v === false).length;
    const rows = RUN.leads.slice().sort((a, b) => weight(b) - weight(a));
    const cell = (l, ch) => {
      const c = l.consent || {}, r = (c.revoked || []).find((x) => x.channel === ch);
      if (c.opted_out_all) return '<span class="pill no">opted out</span>';
      if (r) return `<span class="pill no">withdrawn ${hm(r.t)}</span>`;
      if ((c.permissions || {})[ch] === false) return '<span class="pill no">not given</span>';
      return `<span class="pill ok">allowed</span>${(l.channels || []).includes(ch) ? ' <span class="muted" style="font-size:12.5px">used</span>' : ''}`;
    };
    main.innerHTML = `${head('Consent', 'The agent checks a lead\'s consent for a channel before every message or call. Even an attempt on a closed channel would fail the audit.')}
      <div class="grid g-4">
        <div class="card">${stat('Opted out of everything', t.opted_out, 'never contacted')}</div>
        <div class="card">${stat('Withdrew one channel', t.channel_revoked, 'the agent moved to another channel')}</div>
        <div class="card">${stat('Sends after a withdrawal', t.sends_after_revoke, t.sends_after_revoke ? 'needs a look' : 'none', !t.sends_after_revoke)}</div>
        <div class="card">${stat('Replies read for an opt-out', RUN.guard?.by_decision?.inbound ?? '–', 'before anything else happens')}</div>
      </div>
      <div class="tablewrap mt"><div class="tablescroll"><table><thead><tr><th>Person</th><th>Voice</th><th>WhatsApp</th><th>E-mail</th><th class="num">Sends after withdrawal</th></tr></thead><tbody>
        ${rows.map((l) => `<tr class="link" data-href="#lead/${esc(l.id)}"><td><div class="who">${av(l)}${leadLink(l.id, l.name)}</div></td><td>${cell(l, 'voice')}</td><td>${cell(l, 'whatsapp')}</td><td>${cell(l, 'email')}</td><td class="num">${(l.consent?.revoked || []).length || l.consent?.opted_out_all ? `${l.consent.sends_after_revoke}${l.consent.sends_after_revoke ? '' : ' ✓'}` : '–'}</td></tr>`).join('')}
      </tbody></table></div></div>`;
  }

  /* ---------- guard rewrites ---------- */
  function pageGuard() {
    crumbs([['Guard rewrites']]);
    const all = RUN.rewrites || [];
    const g = RUN.guard || {};
    const rc = {};
    all.forEach((r) => (r.rules || []).forEach((x) => { rc[x.rule] = (rc[x.rule] || 0) + 1; }));
    const keys = ['all', ...Object.keys(rc).sort((a, b) => rc[b] - rc[a])];
    const rows = all.filter((r) => ui.guardRule === 'all' || (r.rules || []).some((x) => x.rule === ui.guardRule));
    const sent = (g.by_decision?.allow || 0) + (g.by_decision?.rewrite || 0);
    main.innerHTML = `${head('Guard rewrites', `The guard checks every draft before it goes out: code rules for consent and prices, a classifier for promises, travel claims and invented facts. ${all.length} of ${sent} checked sends were stopped and rewritten; the customer only saw the version on the right.`)}
      <div class="seg" role="group" aria-label="Filter by rule" style="margin-bottom:16px">${keys.map((k) => `<button type="button" data-gr="${k}" aria-pressed="${ui.guardRule === k}">${k === 'all' ? 'All' : esc(RULE[k] || k)}<em>${k === 'all' ? all.length : rc[k]}</em></button>`).join('')}</div>
      <div class="rw">${rows.map((r) => `<article class="rw__item">
        <div class="rw__head">${av({ id: r.lead_id, name: r.name })}${leadLink(r.lead_id, r.name)}<span class="pill no">${esc((r.rules || []).map((x) => RULE[x.rule] || x.rule).join(', '))}</span><span class="muted">${esc(r.action === 'voice_turn' ? 'on the call' : r.sent_channel ? `on ${CH_SHORT[r.sent_channel]}` : '')}</span><time>${hms(r.t)}</time></div>
        <div class="rw__pair"><div class="draft"><small>Stopped draft</small>${esc(r.draft || '–')}</div><div class="sent"><small>What the customer got</small>${esc(r.sent || 'Nothing was sent.')}</div></div>
        ${(r.rules || []).map((x) => `<p class="rule">${esc(x.message)}</p>`).join('')}
      </article>`).join('') || '<p class="muted">No rewrites.</p>'}</div>`;
  }


  /* ---------- reliability ---------- */
  const FAIL_WORDS = {
    SIMULATION_NOT_ACTIVE: 'The call had already timed out on the sandbox side',
    PRECONDITION_FAILED: 'The lead changed after the agent read it',
    RATE_LIMITED: 'Rate limited',
  };
  function nextWords(f) {
    const parts = [];
    if (f.next) {
      if (f.next.kind === 'log_activity') parts.push(`logged a call summary at ${hms(f.next.t)}`);
      else if (f.next.kind === f.kind && f.next.status === 'done') parts.push(`read the lead again and the write went through at ${hms(f.next.t)}`);
      else parts.push(`${(ACTION[f.next.kind] || f.next.kind).toLowerCase()} at ${hms(f.next.t)}`);
    }
    if (f.then_message) parts.push(`followed up on ${CH_SHORT[f.then_message.channel] || f.then_message.channel} at ${hms(f.then_message.t)}`);
    return parts.length ? cap(joinWords(parts)) + '.' : 'Nothing further.';
  }
  function pageReliability() {
    crumbs([['Reliability']]);
    const R = RUN.reliability;
    if (!R) { main.innerHTML = head('Reliability', 'This export has no reliability data. Re-run scripts/export_dashboard.py.'); return; }
    const s = R.sends, api = R.api, L = R.limits || {}, ev = R.events || {}, tests = R.tests;
    const ok2xx = api.by_status?.['2xx'] || 0;
    const tpl = Object.entries(R.templates || {}).map(([k, v]) => `<span class="pill">${esc(k.replace(/_/g, ' '))} · ${v}</span>`).join(' ');
    main.innerHTML = `${head('Reliability', 'How the agent behaves when something fails: the model, the sandbox API or a voice call. Every number here is measured from this run.')}
      <div class="grid g-4">
        <div class="card">${stat('Sandbox API calls', api.calls, `${ok2xx} succeeded, ${api.calls - ok2xx} returned an error`)}</div>
        <div class="card">${stat('Rate limited (429)', api.rate_limited, api.rate_limited ? 'waited as Retry-After said' : 'none this run; the path is unit-tested', !api.rate_limited)}</div>
        <div class="card">${stat('Events received', ev.unique, `${ev.errors} failed to process`, !ev.errors)}</div>
        <div class="card">${stat('Unit tests', tests ? tests.passed ?? '–' : '–', tests ? tests.summary : 'not run in this export', tests?.ok)}</div>
      </div>

      <div class="grid g-21 mt">
        <section class="card" aria-labelledby="loop-h">
          <div class="card__head"><h2 id="loop-h">When the model gets it wrong</h2><a href="#guard">See the rewrites</a></div>
          <ol class="steps">
            <li><time></time><span class="rail"><span class="ic">${I.chat}</span></span><div class="body"><b>Compose writes a draft</b><p>From the engine's moves and the facts it may use.</p></div></li>
            <li><time></time><span class="rail"><span class="ic">${I.shield}</span></span><div class="body"><b>The guard checks it</b><p>Consent, prices and promises. A pass is sent; a block stops the send.</p></div></li>
            <li><time></time><span class="rail"><span class="ic bad">${I.x}</span></span><div class="body"><b>A rejected draft goes back with the reason</b><p>Compose tries again with the guard's feedback, up to three times.</p></div></li>
            <li><time></time><span class="rail"><span class="ic ok">${I.check}</span></span><div class="body"><b>After three tries, a safe template</b><p>A fixed message that cannot state a price or a promise. If the model is down, it goes out at once instead of silence.</p></div></li>
          </ol>
          ${hbars([
            { l: 'First draft passed', v: s.first_try },
            { l: 'After one rewrite', v: s.one_rewrite },
            { l: 'After two rewrites', v: s.two_rewrites },
            { l: 'Safe template', v: s.template, soft: true },
            { l: 'Blocked', v: s.blocked, soft: true },
          ])}
          <p class="muted mt" style="font-size:13px">${s.total} sends in this run. Templates used: ${tpl || 'none'}. Extract read ${R.extract.read} customer messages and failed on ${R.extract.failed}; a message it cannot read never counts as a yes.</p>
        </section>
        <section class="card" aria-labelledby="lim-h">
          <div class="card__head"><h2 id="lim-h">Limits under load</h2></div>
          <ul class="checklist">
            <li>${okIc()}<div>One worker per lead<small>Events for a lead are handled in order, so two replies never race</small></div></li>
            <li>${okIc()}<div>${L.max_parallel_leads ?? '–'} leads at once<small>Others wait for a free slot</small></div></li>
            <li>${okIc()}<div>${L.max_llm ?? '–'} model calls and ${L.max_calls ?? '–'} voice calls at once<small>Backpressure on the slowest parts</small></div></li>
            <li>${okIc()}<div>Up to ${L.max_attempts ?? '–'} tries per API call<small>Waits as Retry-After says, else ${L.backoff_base ?? '–'} s doubling to ${L.backoff_cap ?? '–'} s</small></div></li>
            <li>${okIc()}<div>The same idempotency key on every retry<small>${api.retried_writes} writes needed a retry; ${R.orders.leads_with_two} leads got two orders</small></div></li>
            <li>${okIc(!ev.errors)}<div>Events stored once by event ID<small>${ev.unique} unique events; a repeat is dropped before it reaches a worker</small></div></li>
          </ul>
        </section>
      </div>

      <section class="card mt" aria-labelledby="fail-h">
        <div class="card__head"><h2 id="fail-h">Failures and what happened next</h2><p>${R.failures.length} failed API calls, ${ev.calls_timed_out} voice calls timed out</p></div>
        <div class="tablescroll"><table><thead><tr><th>Time</th><th>Lead</th><th>Call</th><th>What went wrong</th><th>What the agent did next</th></tr></thead><tbody>
        ${R.failures.map((f) => `<tr><td class="mono">${hms(f.t)}</td><td>${leadLink(f.lead_id, f.name)}</td><td>${esc(ACTION[f.kind] || f.kind)}</td><td><span class="pill no">${esc(f.status || '')} ${esc(f.code || '')}</span><br><small class="muted">${esc(FAIL_WORDS[f.code] || f.error)}</small></td><td>${esc(nextWords(f))}</td></tr>`).join('') || '<tr><td colspan="5" class="empty-row">No failed calls in this run.</td></tr>'}
        </tbody></table></div>
      </section>

      <div class="grid g-2 mt">
        <section class="card"><div class="card__head"><h2>Events by type</h2><p>From /events</p></div>
          ${hbars(Object.entries(ev.by_type || {}).slice(0, 10).map(([k, v]) => ({ l: k, v })))}</section>
        <section class="card"><div class="card__head"><h2>Speed</h2><p>Median per call</p></div>
          ${hbars([
            { l: 'Model call', v: Math.round((RUN.llm?.p50_s || 0) * 1000), tip: `Model call, median: ${RUN.llm?.p50_s} s` },
            { l: 'Guard classifier', v: R.guard_p50_ms || 0 },
            { l: 'Sandbox API', v: api.p50_ms || 0 },
          ], (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${v} ms`))}
          <p class="muted mt" style="font-size:13px">A text reply needs two model calls, so the model is where the time goes. API calls: ${api.p95_ms} ms at the 95th percentile.</p></section>
      </div>`;
  }

  /* ---------- grader ---------- */
  function pageGrader() {
    crumbs([['Grader']]);
    const ev = RUN.eval;
    if (!ev) { main.innerHTML = head('Grader', 'No /dev/evaluate result for this run.'); return; }
    const res = ev.results || [];
    main.innerHTML = `${head(`Grader: ${res.filter((r) => r.pass).length} of ${res.length} passed`, `The sandbox's own /dev/evaluate on ${esc(ev.agent_version)}, ${esc((ev.evaluated_at || '').replace('T', ' ').slice(0, 16))} UTC. Each row is one open scenario and the lead it ran on.`)}
      <div class="grid g-21">
        <div class="tablewrap"><div class="tablescroll"><table><thead><tr><th>Scenario</th><th>What it checks</th><th class="hide-sm">Lead</th><th>Result</th></tr></thead><tbody>
        ${res.map((r) => `<tr><td class="mono">${esc(r.scenario)}</td><td><b style="font-weight:500">${esc(cap(r.assertion.replace(/_/g, ' ')))}</b><br><span class="muted" style="font-size:13px">${esc(r.dimension)}</span><div class="ids" style="margin-top:6px">${(r.checks || []).map((c) => `<span>${c.pass ? '✓' : '✗'} ${esc(c.name.replace(/_/g, ' '))}: ${esc(JSON.stringify(c.actual))}</span>`).join('')}</div></td><td class="hide-sm">${leadLink(r.lead_id)}</td><td>${r.pass ? `<span class="pill ok">pass · ${esc(r.score)}</span>` : `<span class="pill no">fail · ${esc(r.score)}</span>`}</td></tr>`).join('')}
        </tbody></table></div></div>
        <section class="card" style="align-self:start"><div class="card__head"><h2>Across versions</h2></div>${history()}<p class="muted mt" style="font-size:13px">Every version was graded on the same dev run. The experiments behind each jump are in docs/experiments.</p></section>
      </div>`;
  }

  /* ---------- routing ---------- */
  function route() {
    if (!RUN) return;
    let h = decodeURIComponent(location.hash.slice(1)) || 'overview';
    if (/^lead_\d+$/.test(h)) { history.replaceState(null, '', `#lead/${h}`); h = `lead/${h}`; }
    const [page, arg] = h.split('/');
    const nav = page === 'lead' ? 'leads' : page;
    document.querySelectorAll('.nav a').forEach((a) => (a.dataset.page === nav ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
    document.body.classList.remove('menu-open');
    $('.bar__menu')?.setAttribute('aria-expanded', 'false');
    const pages = { overview: pageOverview, leads: pageLeads, orders: pageOrders, activity: pageActivity, consent: pageConsent, guard: pageGuard, reliability: pageReliability, grader: pageGrader };
    if (page === 'lead' && arg) pageLead(arg);
    else (pages[page] || pageOverview)();
  }

  /* ---------- events ---------- */
  document.addEventListener('click', (e) => {
    const t = e.target;
    const lf = t.closest('[data-lf]'); if (lf) { ui.leadFilter = lf.dataset.lf; document.querySelectorAll('[data-lf]').forEach((b) => b.setAttribute('aria-pressed', String(b === lf))); leadRows(); return; }
    const af = t.closest('[data-af]'); if (af) { ui.actFilter = af.dataset.af; ui.actLimit = 120; pageActivity(); return; }
    const gr = t.closest('[data-gr]'); if (gr) { ui.guardRule = gr.dataset.gr; pageGuard(); return; }
    if (t.closest('[data-more]')) { ui.actLimit += 120; pageActivity(); return; }
    const tab = t.closest('[data-tab]'); if (tab) { ui.leadTab = tab.dataset.tab; const id = location.hash.split('/')[1]; if (id) pageLead(id); return; }
    const m = t.closest('[data-menu]');
    if (m) { const open = m.dataset.menu === 'open'; document.body.classList.toggle('menu-open', open); $('.bar__menu').setAttribute('aria-expanded', String(open)); if (open) $('.nav a')?.focus(); return; }
    const row = t.closest('tr[data-href]');
    if (row && !t.closest('a')) location.hash = row.dataset.href;
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && document.body.classList.contains('menu-open')) { document.body.classList.remove('menu-open'); $('.bar__menu').focus(); } });
  window.addEventListener('hashchange', () => { route(); window.scrollTo(0, 0); });
  const tip = $('#tip');
  document.addEventListener('pointermove', (e) => {
    const el = e.target.closest('[data-tip]');
    if (!el) { tip.hidden = true; return; }
    tip.textContent = el.dataset.tip; tip.hidden = false;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = e.clientY + 16 + 'px';
  });

  load(true);
})();
