'use strict';
const $ = (id) => document.getElementById(id);
const VIEWS = ['dashboard','fix','discovery','connectivity','monitor','statistics','recommendations','reports','access'];
let state = null, toastTimer, loadWarned = false;
let selectedNode = null;          // ip selected on the network map
let selectedMonitor = null;       // ip shown on the live monitor page
const series = {};                // ip -> [[t_ms, rtt|null, jitter|null, kind], ...]
let hoverT = null;                // crosshair time (ms) on monitor charts
let fetchingSeries = false;

/* ---------- utilities ---------- */
async function request(path, body) {
  const response = await fetch(path, body === undefined ? {cache:'no-store'} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) { const e = new Error(data.error || `Request failed (${response.status})`); e.status = response.status; throw e; }
  return data;
}
function toast(message, error=false) {
  const box=$('toast'); box.textContent=message; box.classList.toggle('error',error); box.classList.add('show');
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>box.classList.remove('show'),3600);
}
function escapeHtml(text) {
  return String(text ?? '').replace(/[&<>"']/g, ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}
function fmt(value,suffix='') { return value == null ? 'N/A' : `${Number(value).toFixed(2)}${suffix}`; }
function ms(value) { return value == null ? '—' : `${Math.round(value)} ms`; }
function pct(value) { return value == null ? '—' : `${Number(value).toFixed(value < 10 && value > 0 ? 1 : 0)}%`; }
/* Only touch the DOM when markup changed, so clicks are never lost to a re-render. */
const lastHtml = new WeakMap();
function setHtml(el, html) { if (lastHtml.get(el) !== html) { el.innerHTML = html; lastHtml.set(el, html); } }
function clock(t) { return new Date(t).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}); }
const isAdmin = () => !!state?.auth?.admin;
const LOCK = '<span class="lock-ico" role="img" aria-label="administrator only"></span>';
const lock = (needsAdmin) => needsAdmin && !isAdmin() ? LOCK : '';

function navigate(name) {
  if (!VIEWS.includes(name)) name = 'dashboard';
  document.querySelectorAll('.view').forEach(el=>el.classList.toggle('active',el.id===`view-${name}`));
  document.querySelectorAll('.nav-item').forEach(el=>el.classList.toggle('active',el.dataset.view===name));
  const nav=document.querySelector(`.nav-item[data-view="${name}"]`);
  $('crumb').textContent=(nav?.childNodes[1]?.textContent||name).trim().toUpperCase();
  if (location.hash !== `#${name}`) history.replaceState(null,'',`#${name}`);
  if (name === 'monitor') { renderCharts(); fetchSeries(); }
}

/* ---------- state sync ---------- */
async function sync() { try { const first=!state;state=await request('/api/state');state._updateControls=first;render(); } catch(e) { toast(e.message,true); } }
async function post(path,body) {
  try { state=await request(path,body);state._updateControls=true;render();return true; }
  catch(e) { if (e.status===401) { showLogin(); } toast(e.message,true); return false; }
}

/* ---------- device helpers ---------- */
function node(ip) { return state?.map?.nodes?.find(n=>n.ip===ip) || null; }
function monitorOf(ip) { return state?.monitors?.find(m=>m.ip===ip) || null; }
function accessTag(a, routerBlocked=false) {
  const text={trusted:'Trusted',blocked:'Blocked',unknown:'Unknown'}[a?.status]||'Unknown';
  return (routerBlocked?'<span class="tag blocked">Router-blocked</span> ':'')+`<span class="tag ${escapeHtml(a?.status||'unknown')}">${text}</span>${a?.label?`<span class="tag-note">${escapeHtml(a.label)}</span>`:''}`;
}
function healthTag(h) {
  const label={good:'Good',fair:'Fair',poor:'Poor',down:'Down',waiting:'Waiting'}[h]||'—';
  return `<span class="tag h-${escapeHtml(h||'waiting')}">${label}</span>`;
}
function button(kind, label, ip='', extra='', cls='small-button') {
  return `<button class="${cls}" data-act="${kind}" data-ip="${escapeHtml(ip)}" ${extra}>${label}</button>`;
}
/* Action buttons for a device; router and this computer never get block/disconnect. */
function deviceButtons(ip, role='device', options={}) {
  const m=monitorOf(ip), a=node(ip)?.access || {status:'unknown'}, parts=[];
  parts.push(m?.running ? button('view-monitor','Graph ∿',ip) : button('monitor','Monitor ∿',ip));
  if (options.test) parts.push(button('retest','Test',ip,'data-count="20"'));
  if (role==='device') {
    if (a.status!=='trusted') parts.push(button('trust','Trust'+lock(true),ip));
    if (a.status==='blocked') parts.push(button('unblock','Unblock'+lock(true),ip));
    else parts.push(button('block','Block…'+lock(true),ip,'','small-button danger'));
    if (a.status!=='blocked') parts.push(button('disconnect','Disconnect…'+lock(true),ip,'','small-button danger'));
  }
  if (role==='router') parts.push(button('router','Router page ↗',ip));
  if (options.rename) parts.push(button('rename','Rename'+lock(true),ip));
  return `<div class="row-actions">${parts.join('')}</div>`;
}
function deviceCell(id, mac) {
  id=id||{};
  const brand=id.vendor && !(id.display||'').startsWith(id.vendor) ? id.vendor : '';
  const sub=[id.kind_label, brand, id.model].filter(Boolean).join(' · ');
  return `<b class="dev-name">${escapeHtml(id.display||'Unidentified device')}</b>${id.custom?'<span class="tag-note inline">renamed</span>':''}`+
    `<span class="tag-note">${escapeHtml(sub)}</span>`+
    (mac?`<span class="tag-note mono">${escapeHtml(mac)}${id.private_mac?' · private MAC':''}</span>`:'');
}
const selected=new Set();   // ips ticked in the Connected devices table

/* ---------- adapters ---------- */
function showInterfaces(updateAuth=false) {
  const select=$('adapter');
  const previous=state?.selected;
  const interfaceKey=(state?.interfaces||[]).map(x=>`${x.adapter}|${x.ip}|${x.network}`).join(';');
  const interfacesChanged=interfaceKey!==showInterfaces.key;
  showInterfaces.key=interfaceKey;
  if (!state?.interfaces?.length) {
    setHtml(select, state?.adapters_checked
      ? '<option value="">No active IPv4 adapter found. Connect Wi-Fi/LAN, then press ↻</option>'
      : '<option value="">Loading local adapters…</option>');
    if(interfacesChanged)$('subnet').value='';
    if(updateAuth||interfacesChanged)$('authorized').checked=false;
    return;
  }
  setHtml(select, state.interfaces.map((x,i)=>`<option value="${i}">${escapeHtml(x.adapter)} · ${escapeHtml(x.ip)} · ${escapeHtml(x.network)}</option>`).join(''));
  if (document.activeElement!==select) select.value=previous ?? 0;
  const item=state.interfaces[Number(select.value)];
  if (interfacesChanged) $('subnet').value=item.network;
  if(updateAuth||interfacesChanged) $('authorized').checked=!!state.authorized;
}

/* ---------- network map ---------- */
const MAP_W=820, MAP_H=440;
function layoutMap(nodes) {
  const center={x:MAP_W/2,y:MAP_H/2}, pos={};
  const router=nodes.find(n=>n.role==='router');
  const ring=nodes.filter(n=>n!==router);
  if (router) pos[router.ip]=center; else if (ring.length) { pos[ring[0].ip]=center; ring.shift(); }
  const outer=ring.length>16 ? Math.ceil(ring.length*0.6) : ring.length;
  ring.forEach((n,i)=>{
    const inOuter=i<outer, count=inOuter?outer:ring.length-outer, k=inOuter?i:i-outer;
    const rx=inOuter?330:200, ry=inOuter?170:100, angle=-Math.PI/2+(2*Math.PI*k)/Math.max(count,1)+(inOuter?0:Math.PI/count);
    pos[n.ip]={x:center.x+rx*Math.cos(angle), y:center.y+ry*Math.sin(angle)};
  });
  return pos;
}
function renderMap() {
  const map=state.map||{nodes:[]}, nodes=map.nodes;
  const empty=$('map-empty'), svg=$('map');
  if (!nodes.length) {
    empty.hidden=false; empty.textContent=state.adapters_checked?'No adapter selected. Connect Wi-Fi/LAN and press ↻.':'Loading local adapters…';
    setHtml(svg,''); setHtml($('map-detail'),''); return;
  }
  empty.hidden=nodes.length>2;
  if (nodes.length<=2) empty.textContent='Run Discovery to place the devices on your network on this map.';
  if (!selectedNode || !nodes.some(n=>n.ip===selectedNode)) selectedNode=(nodes.find(n=>n.role==='device')||nodes[0]).ip;
  const pos=layoutMap(nodes), hub=nodes.find(n=>n.role==='router')||nodes[0];
  const links=nodes.filter(n=>n!==hub).map(n=>{
    const a=pos[hub.ip], b=pos[n.ip], m=n.monitor, h=m?.running?m.health:'';
    const label=m?.running ? (m.current_state==='reply'?ms(m.current_ms):m.current_state==='lost'?'lost':'') : '';
    return `<line class="link ${h?`h-${escapeHtml(h)}`:''}" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"/>`+
      (label?`<text class="link-label" x="${(a.x+b.x)/2}" y="${(a.y+b.y)/2-4}">${escapeHtml(label)}</text>`:'');
  }).join('');
  const glyph=n=>n.role==='router'?'GW':n.role==='self'?'PC':`.${n.ip.split('.').pop()}`;
  const kind=n=>n.role==='router'?'router':n.role==='self'?'self':n.access.status;
  const circles=nodes.map(n=>{
    const p=pos[n.ip], sel=n.ip===selectedNode, name=n.identity?.display||n.ip;
    const short=name.length>16?name.slice(0,15)+'…':name;
    const live=n.monitor?.running?`<circle class="live-ring h-${escapeHtml(n.monitor.health)}" r="27" cx="${p.x}" cy="${p.y}"/>`:'';
    return `<g class="map-node ${kind(n)}${sel?' selected':''}" data-node="${escapeHtml(n.ip)}" tabindex="0" role="button" aria-label="${escapeHtml(`${n.role} ${n.ip} ${n.hostname||''} ${n.access.status}`)}">
      ${live}<circle class="hit" r="34" cx="${p.x}" cy="${p.y}"/><circle class="body" r="21" cx="${p.x}" cy="${p.y}"/>
      <text class="glyph" x="${p.x}" y="${p.y+4}">${escapeHtml(glyph(n))}</text>
      <text class="name" x="${p.x}" y="${p.y+38}">${escapeHtml(short)}</text></g>`;
  }).join('');
  const more=map.hidden?`<text class="link-label" x="${MAP_W-10}" y="${MAP_H-10}" text-anchor="end">+${map.hidden} more in the table below</text>`:'';
  setHtml(svg, links+circles+more);
  $('map-meta').textContent=`${map.network||''}${map.gateway?` · router ${map.gateway}`:''} · ${nodes.filter(n=>n.role==='device').length} device(s)`;
  renderMapDetail(node(selectedNode));
}
function renderMapDetail(n) {
  if (!n) return setHtml($('map-detail'),'');
  const m=n.monitor, roleName={router:'Router / gateway',self:'This computer',device:'Device'}[n.role], id=n.identity||{};
  const rows=[['IP address',n.ip],['Type',id.kind_label||'—'],['Brand',id.vendor||(id.private_mac?'Hidden (private MAC)':'Unknown')]];
  if (id.model) rows.push(['Model',id.model]);
  rows.push(['MAC',n.mac?n.mac+(id.private_mac?' (private)':''):'Not in ARP cache'],
            ['Identified by',id.custom?'Name set by admin':(id.sources||[]).join(', ')||'No source answered']);
  if (n.rtt_ms!=null) rows.push(['Discovery ping',ms(n.rtt_ms)]);
  const liveRows=m?[['Live ping',m.current_state==='lost'?'lost':ms(m.current_ms)],['Jitter',ms(m.jitter_ms)],['Packet loss',pct(m.loss_percent)]]:[];
  const note=n.role==='self'?'<p class="muted">This is the computer running the monitor.</p>'
    : n.role==='router'?'<p class="muted">Blocking the router would cut this computer off, so it is not offered. Use the router page to manage devices network-wide.</p>':'';
  setHtml($('map-detail'), `<div class="detail-head"><span class="eyebrow">${escapeHtml(roleName.toUpperCase())}</span><h3>${escapeHtml(n.role==='self'?(n.hostname||id.display):(id.display||n.ip))}</h3>
    ${n.role==='device'?accessTag(n.access,n.router_blocked):''} ${m?.running?healthTag(m.health):''}</div>
    <dl class="detail-list">${rows.concat(liveRows).map(([k,v])=>`<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`).join('')}</dl>
    ${note}${n.role==='self'?'':deviceButtons(n.ip,n.role,{test:true,rename:true})}`);
}

/* ---------- tables ---------- */
function renderDeviceTables() {
  const devices=state.discovery?.devices||[];
  setHtml($('devices'), devices.length ? devices.map(run=>{
    const role=run.ip===state.map?.gateway?'router':'device';
    return `<tr><td>${escapeHtml(run.ip)}</td><td>${deviceCell(run.identity,run.mac)}</td><td>${fmt(run.statistics.average_ms,' ms')}</td><td>${fmt(run.statistics.loss_percent,'%')}</td><td>${role==='router'?'<span class="tag router">Router</span>':accessTag(run.access,run.router_blocked)}</td><td>${deviceButtons(run.ip,role,{test:true})}</td></tr>`;
  }).join('') : '<tr><td colspan="6" class="empty-cell">Your discovery results will appear here.</td></tr>');
  const nodes=(state.map?.nodes||[]).filter(n=>n.role!=='self');
  const present=new Set(nodes.map(n=>n.ip));
  [...selected].forEach(ip=>{ if(!present.has(ip)) selected.delete(ip); });
  $('overview-count').textContent=`${nodes.filter(n=>n.role==='device').length} DEVICES`;
  setHtml($('overview-devices'), nodes.length ? nodes.map(n=>{
    const m=n.monitor, live=a=>m?.running?`${healthTag(m.health)} <span class="muted">${m.current_state==='lost'?'lost':ms(m.current_ms)}</span>`:n.access.status==='blocked'?'<span class="muted">not probed</span>':'<span class="muted">—</span>';
    const ip=escapeHtml(n.ip), check=`<input type="checkbox" class="row-check" data-check="${ip}" aria-label="Select ${ip}" ${selected.has(n.ip)?'checked':''}>`;
    return `<tr class="${n.ip===selectedNode?'row-selected':''}${selected.has(n.ip)?' row-checked':''}"><td class="check-col">${check}</td><td><button class="link-button" data-select-node="${ip}">${ip}</button></td><td>${deviceCell(n.identity,n.mac)}</td><td>${n.role==='router'?'<span class="tag router">Router</span>':accessTag(n.access,n.router_blocked)}</td><td>${live()}</td><td>${deviceButtons(n.ip,n.role)}</td></tr>`;
  }).join('') : '<tr><td colspan="6" class="empty-cell">Run Discovery to list connected devices.</td></tr>');
  $('bulk-bar').hidden=!selected.size;
  $('bulk-count').textContent=`${selected.size} selected`;
  const all=$('select-all'); all.checked=nodes.length>0&&selected.size===nodes.length; all.indeterminate=selected.size>0&&selected.size<nodes.length;
}

/* ---------- action items ---------- */
/* Each problem: plain-language title, what it means, what to do, and one highlighted fix button. */
function renderActions(container, limit=0, severity='') {
  let items=state.action_items||[];
  if (severity) items=items.filter(i=>i.severity===severity);
  if (limit) items=items.filter(i=>i.severity!=='good').slice(0,limit);
  const cls=a=>a.primary?'small-button primary':/block|disconnect/.test(a.kind)?'small-button danger':'small-button';
  setHtml(container, items.map(item=>`<article class="action-item sev-${escapeHtml(item.severity)}">
    <div class="action-main"><span class="sev-tag sev-${escapeHtml(item.severity)}">${escapeHtml((item.label||item.severity).toUpperCase())}</span>
    <div><b>${escapeHtml(item.title)}</b><p>${escapeHtml(item.detail)}</p>${item.fix?`<p class="fix-line"><b>What to do:</b> ${escapeHtml(item.fix)}</p>`:''}</div></div>
    <div class="row-actions">${item.actions.map(a=>button(a.kind, (a.primary?'✓ ':'')+escapeHtml(a.label)+lock(a.admin), a.ip||'',
      `${a.view?`data-view="${escapeHtml(a.view)}"`:''} ${a.count?`data-count="${Number(a.count)}"`:''}`, cls(a))).join('')}</div></article>`).join(''));
}
function renderFixPanel() {
  const problems=(state.action_items||[]).filter(i=>i.severity==='critical'||i.severity==='warning');
  const tips=(state.action_items||[]).filter(i=>i.severity==='info');
  $('fix-title').textContent=problems.length?`${problems.length} thing${problems.length===1?'':'s'} to fix`:tips.length?'Next steps':'Everything looks fine';
  $('fix-meta').textContent=problems.length?'Press the highlighted button on each one to fix it.':tips.length?'Suggestions to get more out of the app.':'No problems found in the latest checks.';
  $('fix-panel').classList.toggle('has-problems',problems.length>0);
  renderActions($('dash-actions'),3);
  renderFixPage();
}
/* The Fix issues page: problems grouped by how urgent they are. */
function renderFixPage() {
  const items=state.action_items||[], count=sev=>items.filter(i=>i.severity===sev).length;
  const problems=count('critical')+count('warning');
  $('fix-page-meta').textContent=problems?`${problems} problem${problems===1?'':'s'} found. Start at the top.`:'No problems found in the latest checks.';
  for (const sev of ['critical','warning','info','good']) {
    $(`fix-group-${sev}`).hidden=!count(sev);
    const badge=document.querySelector(`[data-count-for="${sev}"]`); if (badge) badge.textContent=count(sev);
    renderActions($(`fix-list-${sev}`),0,sev);
  }
  setHtml($('fix-counts'), [['critical','Needs attention now'],['warning','Should check'],['info','Tips']].map(([sev,label])=>
    `<div class="fix-count sev-${sev}"><strong>${count(sev)}</strong><span>${label}</span></div>`).join(''));
}

/* ---------- access control ---------- */
function syncFirewallOption() {
  const fw=state?.access?.firewall, isBlock=$('access-list').value==='block', usable=!!(isBlock&&fw?.available&&fw?.admin);
  $('access-firewall').disabled=!usable; if(!usable)$('access-firewall').checked=false;
  $('access-firewall-row').classList.toggle('disabled',!usable);
  $('access-firewall-hint').textContent=!isBlock?'Firewall rules apply to blocklist entries only.'
    : !fw?.available?'Windows Firewall is not available on this system.'
    : !fw.admin?'Needs Windows administrator rights: restart with "Start Network Monitor (Admin).bat".'
    : 'Adds an inbound and an outbound block rule on this computer only.';
}
function renderAccess() {
  const access=state.access; if(!access) return;
  const admin=isAdmin(), fw=access.firewall, rows=access.entries, allow=rows.filter(e=>e.list==='allow'), block=rows.filter(e=>e.list==='block');
  const date=t=>escapeHtml((t||'').replace('T',' ').slice(0,16));
  const plural=n=>`${n} ADDRESS${n===1?'':'ES'}`;
  const ctl=(e,html)=>admin?`<div class="row-actions">${html}</div>`:'<span class="muted">Admin only</span>';
  const remove=e=>button('remove','Remove',e.ip,'','small-button danger');
  const move=(e,to,label)=>`<button class="small-button" data-act="move" data-ip="${escapeHtml(e.ip)}" data-to="${to}" data-label="${escapeHtml(e.label)}">${label}</button>`;
  $('allow-count').textContent=plural(allow.length); $('block-count').textContent=plural(block.length);
  setHtml($('allow-rows'), allow.length?allow.map(e=>`<tr><td>${escapeHtml(e.ip)}</td><td>${escapeHtml(e.label||'—')}</td><td>${date(e.added_at)}</td><td>${ctl(e,move(e,'block','Move to blocklist')+remove(e))}</td></tr>`).join(''):'<tr><td colspan="4" class="empty-cell">No trusted devices yet. Use Trust on the map, in Discovery or above.</td></tr>');
  setHtml($('block-rows'), block.length?block.map(e=>{
    const rule=e.rule_present?'<span class="tag blocked">Rule active</span>':e.firewall?'<span class="tag unknown">Rule missing</span>':'<span class="muted">App only</span>';
    const toggle=fw.admin?`<button class="small-button" data-act="fw-toggle" data-ip="${escapeHtml(e.ip)}" data-on="${e.rule_present?'0':'1'}" data-label="${escapeHtml(e.label)}">${e.rule_present?'Remove rule':'Add rule'}</button>`:'';
    return `<tr><td>${escapeHtml(e.ip)}</td><td>${escapeHtml(e.label||'—')}</td><td>${rule}</td><td>${date(e.added_at)}</td><td>${ctl(e,toggle+move(e,'allow','Move to allowlist')+remove(e))}</td></tr>`;}).join(''):'<tr><td colspan="5" class="empty-cell">No blocked addresses.</td></tr>');
  $('fw-pill').textContent=!fw.available?'UNAVAILABLE':fw.admin?'WINDOWS ADMIN':'READ ONLY';
  const orphans=fw.orphan_rules.length?` Rules also exist for unlisted addresses: ${fw.orphan_rules.join(', ')}.`:'';
  $('fw-meta').textContent=fw.error?`Could not read rules: ${fw.error}`
    : `${fw.rules.length} address(es) blocked by rules in the "${fw.group}" group.${orphans} `+(fw.admin?'Firewall changes are enabled.':'Start the app as Windows administrator to add or remove rules.')+(fw.checked_at?` Checked ${fw.checked_at.replace('T',' ').slice(0,19)}.`:'');
  $('fw-remove-all').disabled=!fw.admin||!fw.rules.length;
  $('access-path-pill').title=access.path;
  if(access.load_error&&!loadWarned){toast(access.load_error,true);loadWarned=true}
  syncFirewallOption();
}
function renderAuth() {
  const auth=state.auth||{}; document.body.classList.toggle('is-admin',!!auth.admin);
  $('admin-chip').textContent=auth.admin?`Admin · ${auth.username}`:auth.configured?'Admin sign in':'Set up admin';
  $('admin-chip').classList.toggle('signed-in',!!auth.admin);
  $('account-meta').textContent=auth.admin?`Signed in as ${auth.username}. Sessions end after 30 minutes without activity.`:'';
  $('lock-signin').textContent=auth.configured?'Sign in':'Create admin account';
}

/* ---------- live monitor ---------- */
function rollingLoss(rows) {
  const out=[], recent=[];
  for (const r of rows) {
    if (r[3]!=='error') { recent.push(r[3]==='lost'?1:0); if (recent.length>10) recent.shift(); }
    out.push(recent.length?100*recent.reduce((a,b)=>a+b,0)/recent.length:null);
  }
  return out;
}
async function fetchSeries() {
  if (fetchingSeries || !selectedMonitor || !monitorOf(selectedMonitor)) return;
  fetchingSeries=true;
  try {
    const rows=series[selectedMonitor]||(series[selectedMonitor]=[]);
    const since=rows.length?rows[rows.length-1][0]:0;
    const data=await request(`/api/monitor/series?ip=${encodeURIComponent(selectedMonitor)}&since=${since}`);
    if (data.samples.length) { rows.push(...data.samples); if (rows.length>3600) rows.splice(0,rows.length-3600); renderCharts(); }
  } catch (e) { /* the monitor may have been removed; the next state sync updates the chips */ }
  finally { fetchingSeries=false; }
}
function renderMonitorPanel() {
  const monitors=state.monitors||[];
  if (selectedMonitor && !monitors.some(m=>m.ip===selectedMonitor)) { delete series[selectedMonitor]; selectedMonitor=null; }
  if (!selectedMonitor && monitors.length) selectedMonitor=(monitors.find(m=>m.running)||monitors[0]).ip;
  setHtml($('session-chips'), monitors.length ? monitors.map(m=>`<div class="chip ${m.ip===selectedMonitor?'active':''}">
      <button class="chip-main" data-act="select-monitor" data-ip="${escapeHtml(m.ip)}">${healthTag(m.running?m.health:'waiting')}<b>${escapeHtml(m.target)}</b><span>${m.running?(m.current_state==='lost'?'lost':ms(m.current_ms)):'stopped'}</span></button>
      ${m.running?button('stop-monitor','■',m.ip,'title="Stop monitor"','chip-x'):button('remove-monitor','×',m.ip,'title="Remove"','chip-x')}</div>`).join('')
    : '<span class="muted">No live monitors yet. Start one above, or press Monitor on any device.</span>');
  $('monitor-body').hidden=!selectedMonitor;
  const m=monitorOf(selectedMonitor); if (!m) return;
  const tiles=[['PING NOW', m.current_state==='lost'?'lost':ms(m.current_ms), m.running?`every ${m.interval_ms/1000} s`:(m.stopped_reason||'stopped')],
    ['AVERAGE', ms(m.average_ms), `${m.received} replies`], ['MIN / MAX', m.minimum_ms==null?'—':`${Math.round(m.minimum_ms)} / ${Math.round(m.maximum_ms)} ms`, 'replies only'],
    ['JITTER', ms(m.jitter_ms), 'RFC 3550'], ['PACKET LOSS', pct(m.loss_percent), `${m.attempted-m.received} of ${m.attempted} lost`],
    ['HEALTH', healthTag(m.health), 'project heuristic', true]];
  setHtml($('mon-stats'), tiles.map(([k,v,f,raw])=>`<article class="metric-card small"><div class="metric-top"><span>${k}</span></div><strong>${raw?v:escapeHtml(v)}</strong><div class="metric-foot">${escapeHtml(f)}</div></article>`).join(''));
}

/* Line chart: one series, one axis, recessive grid, crosshair synced across charts. */
function niceMax(v, floor) {
  const target=Math.max(v*1.15, floor);
  const mag=10**Math.floor(Math.log10(target)), steps=[1,2,2.5,5,10];
  return steps.map(s=>s*mag).find(s=>s>=target);
}
function lineChart(svg, xs, ys, opts) {
  const W=Math.max(svg.clientWidth||600,280), H=opts.height||128, L=40, R=12, T=10, B=22;
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const [x0,x1]=opts.xDomain, yMax=opts.yMax ?? niceMax(Math.max(0,...ys.filter(v=>v!=null)), opts.yFloor||5);
  const X=x=>L+(x1===x0?0:(x-x0)/(x1-x0))*(W-L-R), Y=y=>T+(1-y/yMax)*(H-T-B);
  let grid='';
  for (const g of [0,yMax/2,yMax]) grid+=`<line class="grid" x1="${L}" x2="${W-R}" y1="${Y(g)}" y2="${Y(g)}"/><text class="axis" x="${L-6}" y="${Y(g)+3}" text-anchor="end">${Math.round(g)}</text>`;
  const ticks=opts.xTicks(x0,x1).map(([x,label])=>`<text class="axis" x="${X(x)}" y="${H-6}" text-anchor="middle">${escapeHtml(label)}</text>`).join('');
  let path='', area='', open=false, first=null, last=null;
  xs.forEach((x,i)=>{
    const y=ys[i]; if (x<x0) return;
    if (y==null) { if (open) area+=`L${X(last)},${Y(0)}Z`; open=false; return; }
    const cmd=open?'L':'M'; path+=`${cmd}${X(x).toFixed(1)},${Y(y).toFixed(1)}`;
    area+=open?`L${X(x).toFixed(1)},${Y(y).toFixed(1)}`:`M${X(x).toFixed(1)},${Y(0)}L${X(x).toFixed(1)},${Y(y).toFixed(1)}`;
    open=true; last=x; if (first==null) first=x;
  });
  if (open) area+=`L${X(last)},${Y(0)}Z`;
  const lost=(opts.lost||[]).filter(x=>x>=x0).map(x=>`<line class="lost-mark" x1="${X(x)}" x2="${X(x)}" y1="${Y(0)+1}" y2="${Y(0)+7}"/>`).join('');
  let hair='';
  if (opts.hoverX!=null && opts.hoverX>=x0) {
    const i=opts.hoverIndex, y=ys[i];
    hair=`<line class="crosshair" x1="${X(opts.hoverX)}" x2="${X(opts.hoverX)}" y1="${T}" y2="${H-B}"/>`+(y!=null?`<circle class="hover-dot" cx="${X(opts.hoverX)}" cy="${Y(y)}" r="4"/>`:'');
  }
  const lastI=ys.length-1, endDot=lastI>=0&&ys[lastI]!=null&&opts.hoverX==null?`<circle class="end-dot" cx="${X(xs[lastI])}" cy="${Y(ys[lastI])}" r="3.5"/>`:'';
  svg.innerHTML=`${grid}${ticks}<path class="area" d="${area}"/><path class="line" d="${path}"/>${lost}${endDot}${hair}`;
  svg._scale={X,L,R,W,x0,x1};
}
function relTicks(x0,x1) {
  const span=(x1-x0)/1000, label=s=>s<=0?'now':s>=60?`-${Math.floor(s/60)}:${String(Math.round(s%60)).padStart(2,'0')}`:`-${Math.round(s)}s`;
  return [[x0,label(span)],[(x0+x1)/2,label(span/2)],[x1,'now']];
}
function renderCharts() {
  const rows=series[selectedMonitor]||[];
  if (!$('view-monitor').classList.contains('active')) return;
  const win=Number($('mon-window').value)*1000;
  const end=rows.length?rows[rows.length-1][0]:Date.now(), start=win?end-win:(rows.length?rows[0][0]:end-60000);
  const xs=rows.map(r=>r[0]), ping=rows.map(r=>r[1]), jit=rows.map(r=>r[2]), loss=rollingLoss(rows);
  const lost=rows.filter(r=>r[3]==='lost').map(r=>r[0]);
  let hi=null;
  if (hoverT!=null && rows.length) { hi=0; let best=Infinity; xs.forEach((x,i)=>{const d=Math.abs(x-hoverT); if(d<best){best=d;hi=i}}); }
  const common={xDomain:[start,Math.max(end,start+1)], xTicks:relTicks, hoverX:hi!=null?xs[hi]:null, hoverIndex:hi};
  lineChart($('ch-ping'), xs, ping, {...common, lost, yFloor:5});
  lineChart($('ch-jitter'), xs, jit, {...common, yFloor:2});
  lineChart($('ch-loss'), xs, loss, {...common, yMax:100});
  const lastRow=rows[rows.length-1];
  $('ch-ping-now').textContent=lastRow?(lastRow[3]==='lost'?'lost':ms(lastRow[1])):'—';
  $('ch-jitter-now').textContent=lastRow?ms(lastRow[2]):'—';
  $('ch-loss-now').textContent=lastRow?pct(loss[loss.length-1]):'—';
  const tip=$('chart-tip');
  if (hi==null) { tip.hidden=true; }
  else {
    const r=rows[hi]; tip.hidden=false; tip.replaceChildren();
    const add=(value,label)=>{const row=document.createElement('div');const v=document.createElement('b');v.textContent=value;const l=document.createElement('span');l.textContent=label;row.append(v,l);tip.append(row)};
    const t=document.createElement('div'); t.className='tip-time'; t.textContent=clock(r[0]); tip.append(t);
    add(r[3]==='lost'?'lost':r[3]==='error'?'error':ms(r[1]),'Ping'); add(ms(r[2]),'Jitter'); add(pct(loss[hi]),'Loss (last 10)');
    const sc=$('ch-ping')._scale, box=$('chart-panel').getBoundingClientRect(), svgBox=$('ch-ping').getBoundingClientRect();
    const px=svgBox.left-box.left+(sc.X(r[0])/sc.W)*svgBox.width;
    tip.style.left=`${Math.min(Math.max(px+12,8),box.width-150)}px`;
  }
  const recent=rows.slice(-20).reverse();
  setHtml($('sample-rows'), recent.length?recent.map(r=>`<tr><td>${clock(r[0])}</td><td>${escapeHtml(r[3])}</td><td>${r[1]==null?'—':ms(r[1])}</td><td>${ms(r[2])}</td></tr>`).join(''):'<tr><td colspan="4" class="empty-cell">Waiting for samples…</td></tr>');
}
function renderRunChart(last) {
  const probes=last?.probes||[];
  if (!$('view-statistics').classList.contains('active')) return;
  const xs=probes.map(p=>p.sequence), ys=probes.map(p=>p.latency_ms);
  const n=Math.max(probes.length,2);
  lineChart($('ch-run'), xs, ys, {xDomain:[1,n], yFloor:5, lost:probes.filter(p=>p.status!=='reply').map(p=>p.sequence),
    xTicks:(a,b)=>[[a,'#1'],[Math.round((a+b)/2),`#${Math.round((a+b)/2)}`],[b,`#${b}`]]});
  $('ch-run-now').textContent=probes.length?`${probes.length} probes`:'—';
}

/* ---------- main render ---------- */
function render() {
  if(!state) return;
  showInterfaces(!!state._updateControls); delete state._updateControls;
  renderAuth();
  const own=new Set([state.map?.gateway,...(state.interfaces||[]).map(i=>i.ip)]);
  const devices=state.discovery?.devices||[], unknown=devices.filter(d=>d.access?.status==='unknown'&&!own.has(d.ip)).length;
  $('device-count').textContent=state.discovery ? devices.length : '—';
  $('unknown-foot').textContent=state.discovery?`${unknown} unknown · ${devices.length-unknown} trusted, blocked or router`:'From latest subnet discovery';
  const running=(state.monitors||[]).filter(m=>m.running);
  $('monitor-count').textContent=running.length;
  $('monitor-foot').textContent=running.length?running.map(m=>`${m.target}: ${m.health}`).join(' · '):'Continuous ping sessions';
  $('updated').textContent=state.progress || 'Local adapter data';
  const last=state.latest, s=last?.statistics;
  $('latest-status').textContent=s?.status || 'Not measured';
  $('latest-target').textContent=last ? `${last.target} · ${last.ip}` : 'Waiting for a test';
  $('stat-target').textContent=last ? `${last.target} (${last.ip})` : 'No measurements';
  $('stat-time').textContent=last ? `Measured ${last.started_at} · ${last.provenance} · ${last.probes.length} probes` : 'Run a connectivity test to see results.';
  $('avg').textContent=fmt(s?.average_ms,' ms'); $('loss').textContent=fmt(s?.loss_percent,'%'); $('jitter').textContent=fmt(s?.jitter_ms,' ms');
  $('minmax').textContent=s?.minimum_ms==null?'N/A':`${Math.round(s.minimum_ms)} / ${Math.round(s.maximum_ms)} ms`;
  $('reply-count').textContent=s ? `${s.received} replies / ${s.attempted} confirmed attempts · ${s.local_errors} local errors` : 'Loss excludes local errors';
  $('discovery-meta').textContent=state.discovery ? `${state.discovery.network} · ${state.discovery.tested} targets tested${state.discovery.skipped?.length?` · ${state.discovery.skipped.length} blocklisted skipped`:''}${state.discovery.cancelled?' · cancelled':''}` : 'No discovery performed yet.';
  $('device-pill').textContent=`${devices.length} DEVICES`;
  renderMap(); renderDeviceTables();
  $('ping-meta').textContent=last ? `${last.target} · ${last.started_at} · ${s.status}` : 'No probes sent. Select an authorized target to begin.';
  setHtml($('probe-list'), last?.probes?.length ? last.probes.map(probe=>`<div class="probe-row"><span class="probe-num">#${probe.sequence}</span><span class="probe-state ${escapeHtml(probe.status)}">${escapeHtml(probe.status)}</span><span>${fmt(probe.latency_ms,' ms')}</span><span class="muted">${escapeHtml(probe.detail||'ICMP response received')}</span></div>`).join('') : '<div class="empty-state">Individual probe results will appear here.</div>');
  renderRunChart(last);
  renderActions($('report-actions')); renderFixPanel();
  const urgent=(state.action_items||[]).filter(i=>i.severity==='critical'||i.severity==='warning').length;
  $('action-badge').hidden=!urgent; $('action-badge').textContent=urgent;
  setHtml($('advice-list'), (state.recommendations||[]).map(note=>`<div class="advice-item"><span class="advice-mark">✳</span><p>${escapeHtml(note)}</p></div>`).join(''));
  $('advice-meta').textContent=last ? `Based on ${last.target} · ${last.started_at}` : 'General guidance · no measurements yet';
  renderAccess(); renderRouter(); renderMonitorPanel();
  const active=state.busy;
  ['discover','ping','refresh'].forEach(id=>$(id).disabled=active);
  setHtml($('discover'), active?'<span class="spinner"></span> Working…':'Start discovery <span>↗</span>');
  setHtml($('ping'), active?'<span class="spinner"></span> Working…':'Run connectivity test <span>↗</span>');
  $('refresh').title=active?state.progress:'Refresh local adapters';
  let cancel=document.getElementById('cancel-operation');
  if(active&&!cancel){cancel=document.createElement('button');cancel.id='cancel-operation';cancel.className='button button-secondary cancel-button';cancel.textContent='Cancel operation';cancel.onclick=async()=>{try{await request('/api/cancel',{});toast('Cancellation requested. In-flight probes finish within their timeout.')}catch(e){toast(e.message,true)}};document.querySelector('.top-actions').prepend(cancel)}
  if(!active&&cancel)cancel.remove();
  if(state.error){toast(state.error,true);state.error=''}
}

/* ---------- modals ---------- */
let modalReturn=null;
function openModal(html, mount) {
  modalReturn=document.activeElement;
  $('modal-body').innerHTML=html; $('modal').hidden=false;
  mount?.($('modal-body'));
  ($('modal-body').querySelector('[autofocus]')||$('modal-close')).focus();
}
function closeModal() { $('modal').hidden=true; $('modal-body').innerHTML=''; modalReturn?.focus?.(); }
function adminThen(fn) { if (isAdmin()) fn(); else showLogin(fn); }
function showLogin(then) {
  const setup=!state?.auth?.configured;
  openModal(`<h2 id="modal-title">${setup?'Create the administrator account':'Administrator sign in'}</h2>
    <p class="muted">${setup?'Only the administrator can trust, block or disconnect devices. The password is stored as a salted hash on this computer.':'Sign in to trust, block or disconnect devices.'}</p>
    <form id="login-form" class="modal-form"><label class="field"><span>USERNAME</span><input name="username" autocomplete="username" required autofocus></label>
    <label class="field"><span>PASSWORD${setup?' (8+ CHARACTERS)':''}</span><input name="password" type="password" autocomplete="${setup?'new-password':'current-password'}" required></label>
    ${setup?'<label class="field"><span>CONFIRM PASSWORD</span><input name="confirm" type="password" autocomplete="new-password" required></label>':''}
    <p class="form-error" id="login-error" role="alert"></p>
    <div class="button-row"><button class="button button-primary" type="submit">${setup?'Create account':'Sign in'} <span>↗</span></button><button class="button button-secondary" type="button" data-close>Cancel</button></div></form>`,
  body=>body.querySelector('#login-form').addEventListener('submit',async e=>{
    e.preventDefault(); const f=new FormData(e.target), err=body.querySelector('#login-error');
    if (setup && f.get('password')!==f.get('confirm')) { err.textContent='Passwords do not match.'; return; }
    try { state=await request(setup?'/api/auth/setup':'/api/auth/login',{username:f.get('username'),password:f.get('password')}); render(); closeModal(); toast(`Signed in as ${state.auth.username}.`); then?.(); }
    catch (x) { err.textContent=x.message; }
  }));
}
function blockDialog(ip) {
  const n=node(ip), fw=state.access.firewall, can=fw.available&&fw.admin;
  openModal(`<h2 id="modal-title">Block ${escapeHtml(ip)}</h2>
    <p class="muted">${escapeHtml(n?.identity?.display||'Unidentified device')} · ${escapeHtml(n?.identity?.kind_label||'')}${n?.mac?` · MAC ${escapeHtml(n.mac)}`:''}</p>
    <form id="block-form" class="modal-form"><label class="field"><span>LABEL (OPTIONAL)</span><input name="label" maxlength="64" value="${escapeHtml(n?.identity?.display||'')}" autofocus></label>
    <label class="check-row ${can?'':'disabled'}"><input type="checkbox" name="firewall" ${can?'checked':'disabled'}><span class="check-custom"></span><span><b>Also block in Windows Firewall on this computer</b><small>${can?'Adds inbound and outbound block rules.':'Needs Windows administrator rights (Start Network Monitor (Admin).bat). Without it the block applies inside this app only.'}</small></span></label>
    <div class="alert-note"><span>✳</span><p>This affects this computer only. Use Disconnect… to remove the device from the whole network via your router.</p></div>
    <div class="button-row"><button class="button button-primary danger-primary" type="submit">Block device</button><button class="button button-secondary" type="button" data-close>Cancel</button></div></form>`,
  body=>body.querySelector('#block-form').addEventListener('submit',async e=>{
    e.preventDefault(); const f=new FormData(e.target);
    if (await post('/api/access/set',{ip,list:'block',label:f.get('label'),firewall:f.get('firewall')==='on'})) { closeModal(); toast(`${ip} blocked${f.get('firewall')==='on'?' in Windows Firewall':' in this app'}.`); }
  }));
}
function disconnectDialog(ip) {
  const n=node(ip), gw=state.map?.gateway, fw=state.access.firewall, can=fw.available&&fw.admin;
  openModal(`<h2 id="modal-title">Disconnect ${escapeHtml(n?.identity?.display||ip)}</h2>
    <p class="muted">A computer on the network cannot remove another device from Wi-Fi. Only the router can. Choose how far to go:</p>
    <div class="choice-grid">
      <section class="choice"><span class="eyebrow">OPTION 1 · THIS COMPUTER</span><h3>Cut it off from this PC</h3>
        <p>${can?'Blocks all traffic between this computer and the device using Windows Firewall.':'Adds it to the blocklist. Windows Firewall rules need the app running as Windows administrator.'}</p>
        <button class="button button-secondary danger" id="dc-block">${can?'Block on this PC':'Block in app only'}</button></section>
      <section class="choice"><span class="eyebrow">OPTION 2 · WHOLE NETWORK</span><h3>Remove it at the router</h3>
        ${routerSupported()?`<p>Adds ${n?.mac?`MAC <code>${escapeHtml(n.mac)}</code>`:'the device'} to your ${escapeHtml(state.router.label)} router's MAC filter blacklist. ${state.router.unlocked?'':'You will be asked for the router password (kept in memory only).'}</p>
        <button class="button button-primary danger-primary" id="dc-router-block">Block on router</button>
        <p class="muted">Or do it yourself:</p>`:''}
        <ol class="steps"><li>Open your router's admin page${gw?` (${escapeHtml(gw)})`:''}.</li><li>Find the device by MAC <code id="dc-mac">${escapeHtml(n?.mac||'unknown; run Discovery first')}</code>${n?.mac?' <button class="small-button" id="dc-copy">Copy</button>':''}</li><li>Use its Block / Blacklist / MAC filter option.</li></ol>
        ${gw?`<button class="button button-primary" id="dc-router">Open router page ↗</button>`:'<p class="muted">Router address unknown.</p>'}</section>
    </div><div class="button-row"><button class="button button-secondary" data-close>Close</button></div>`,
  body=>{
    body.querySelector('#dc-block').addEventListener('click',async()=>{ if (await post('/api/access/set',{ip,list:'block',label:n?.identity?.display||'Disconnected',firewall:can})) { toast(`${ip} cut off from this computer.`); closeModal(); }});
    body.querySelector('#dc-router')?.addEventListener('click',()=>openRouter());
    body.querySelector('#dc-router-block')?.addEventListener('click',()=>{ closeModal(); routerBlock(ip, n?.identity?.display||''); });
    body.querySelector('#dc-copy')?.addEventListener('click',async()=>{ try { await navigator.clipboard.writeText(n.mac); toast('MAC address copied.'); } catch { toast('Copy failed; select the MAC text instead.',true); }});
  });
}
function renameDialog(ip) {
  const n=node(ip), id=n?.identity||{};
  openModal(`<h2 id="modal-title">Name ${escapeHtml(ip)}</h2>
    <p class="muted">Detected: ${escapeHtml(id.kind_label||'unknown type')}${id.vendor?` · ${escapeHtml(id.vendor)}`:''}${id.private_mac?' · private MAC':''}. The name is saved against the device's MAC address, so it follows the device if its IP changes. Leave it empty to return to the detected name.</p>
    <form id="rename-form" class="modal-form"><label class="field"><span>DEVICE NAME</span><input name="name" maxlength="64" value="${escapeHtml(id.custom?id.display:'')}" placeholder="${escapeHtml(id.display||'e.g. Mom\'s iPhone')}" autofocus></label>
    <div class="button-row"><button class="button button-primary" type="submit">Save name</button><button class="button button-secondary" type="button" data-close>Cancel</button></div></form>`,
  body=>body.querySelector('#rename-form').addEventListener('submit',async e=>{
    e.preventDefault();
    if (await post('/api/devices/rename',{ip,name:new FormData(e.target).get('name')})) { closeModal(); toast('Device name saved.'); }
  }));
}
function bulkSummary(verb) {
  const r=state.bulk; if (!r) return;
  const skipped=r.skipped.length?` Skipped ${r.skipped.map(s=>`${s.ip} (${s.reason})`).join(', ')}.`:'';
  toast(`${verb} ${r.done.length} device(s).${skipped}`, !r.done.length);
  delete state.bulk;
}
function bulkBlockDialog(ips) {
  const fw=state.access.firewall, can=fw.available&&fw.admin;
  const names=ips.map(ip=>`<li>${escapeHtml(node(ip)?.identity?.display||ip)} <span class="muted">${escapeHtml(ip)}</span></li>`).join('');
  openModal(`<h2 id="modal-title">Block ${ips.length} device(s)</h2>
    <ul class="pick-list">${names}</ul>
    <form id="bulk-block-form" class="modal-form">
    <label class="check-row ${can?'':'disabled'}"><input type="checkbox" name="firewall" ${can?'checked':'disabled'}><span class="check-custom"></span><span><b>Also block in Windows Firewall on this computer</b><small>${can?'Adds inbound and outbound block rules for each device.':'Needs Windows administrator rights (Start Network Monitor (Admin).bat). Without it the block applies inside this app only.'}</small></span></label>
    <div class="alert-note"><span>✳</span><p>The router and this computer are skipped automatically. Blocking affects this computer only; use Disconnect… per device for the router steps.</p></div>
    <div class="button-row"><button class="button button-primary danger-primary" type="submit">Block selected</button><button class="button button-secondary" type="button" data-close>Cancel</button></div></form>`,
  body=>body.querySelector('#bulk-block-form').addEventListener('submit',async e=>{
    e.preventDefault();
    if (await post('/api/access/bulk',{action:'block',ips,firewall:new FormData(e.target).get('firewall')==='on'})) { closeModal(); bulkSummary('Blocked'); selected.clear(); render(); }
  }));
}
function runBulk(kind) {
  const ips=[...selected];
  if (kind==='clear') { selected.clear(); return render(); }
  if (!ips.length) return;
  adminThen(async()=>{
    if (kind==='block') return bulkBlockDialog(ips);
    if (await post('/api/access/bulk',{action:kind,ips})) { bulkSummary(kind==='allow'?'Trusted':'Unblocked'); selected.clear(); render(); }
  });
}
function openRouter() {
  const gw=state.map?.gateway; if (!gw) return toast('Router address unknown.',true);
  window.open(`http://${gw}/`,'_blank','noopener,noreferrer');
}

/* ---------- router control ---------- */
const routerSupported=()=>!!state?.router?.supported;
async function routerBusy(id, fn) { const b=$(id); if (b) b.disabled=true; try { return await fn(); } finally { if (b) b.disabled=false; } }
/* Run fn once router controls are unlocked (asks for the router password if needed). */
function routerThen(fn) { if (state?.router?.unlocked) return fn(); routerUnlockDialog(fn); }
function routerUnlockDialog(then) {
  const r=state.router||{};
  openModal(`<h2 id="modal-title">Unlock router controls</h2>
    <p class="muted">${r.detected?`${escapeHtml(r.label)} ${escapeHtml(r.model||'')} at ${escapeHtml(r.host)}`:`Router at ${escapeHtml(r.host||'unknown address')}`}. Enter the router's own admin login (the one for its web page).</p>
    <form id="router-form" class="modal-form" autocomplete="off"><label class="field"><span>ROUTER USERNAME</span><input name="username" autocomplete="off" required autofocus></label>
    <label class="field"><span>ROUTER PASSWORD</span><input name="password" type="password" autocomplete="off" required></label>
    <div class="alert-note"><span>✳</span><p>Kept in memory only, never saved, and forgotten after 10 minutes idle, on Lock now, on sign-out or when the app closes. The router allows <b>one admin login at a time</b>, so log out of its web page first. A wrong password is not retried; 3 wrong attempts lock the router's login for 1 minute.</p></div>
    <p class="form-error" id="router-error" role="alert"></p>
    <div class="button-row"><button class="button button-primary" type="submit">Unlock <span>↗</span></button><button class="button button-secondary" type="button" data-close>Cancel</button></div></form>`,
  body=>body.querySelector('#router-form').addEventListener('submit',async e=>{
    e.preventDefault(); const form=e.target, f=new FormData(form), err=body.querySelector('#router-error'), go=form.querySelector('[type=submit]');
    go.disabled=true; err.textContent='Logging in to the router…';
    try { state=await request('/api/router/unlock',{username:f.get('username'),password:f.get('password')}); form.reset(); render(); closeModal(); toast('Router controls unlocked.'); then?.(); }
    catch (x) { form.elements.password.value=''; err.textContent=x.status===401?'Sign in to the app first.':x.message; go.disabled=false; }
  }));
}
function routerBlock(ip, label) {
  routerThen(async()=>{
    toast(`Blocking ${label||ip} on the router…`);
    if (await post('/api/router/block',{ip,label})) {
      const r=state.router_result||{}; delete state.router_result;
      toast(`${label||ip} (${r.mac}) blocked on the router.${r.warnings?.length?' '+r.warnings.join(' '):''}`, !!r.warnings?.length);
    }
  });
}
function renderRouter() {
  const r=state.router; if(!r) return;
  const admin=isAdmin(), date=t=>escapeHtml((t||'').replace('T',' ').slice(0,16));
  const where=r.host?` at ${r.host}`:'';
  let meta=!r.host?'Router address unknown. Refresh adapters on the Discovery page.'
    : !r.detected?`Router${where} not identified yet. Use Detect router.`
    : !r.supported?`Router${where} is not supported for automatic blocking yet. Use the Disconnect dialog's manual steps.`
    : `${r.label} ${r.model||''}${where}.`;
  if (r.checked_at) meta+=` MAC filter: ${r.mode==='black'?'blacklist':r.mode||'unknown'} mode${r.filter_enabled===false?' (filtering reported off)':''}, ${r.used}/${r.capacity} entries. Checked ${r.checked_at.replace('T',' ').slice(0,19)}.`;
  if (r.error) meta+=` Last error: ${r.error}`;
  $('router-meta').textContent=meta;
  $('router-pill').textContent=r.unlocked?`UNLOCKED · ${Math.ceil(r.idle_seconds_left/60)} MIN`:'LOCKED';
  $('router-unlock').hidden=r.unlocked||(r.detected&&!r.supported); $('router-lock').hidden=!r.unlocked;
  $('router-detect').hidden=r.detected&&r.supported;
  $('router-check').disabled=!r.host||(r.detected&&!r.supported);
  $('router-reapply').disabled=!r.supported||!r.blocks.length;
  const on=b=>b.on_router===true?'<span class="tag blocked">Blocked</span>':b.on_router===false?'<span class="tag unknown">Missing</span>':'<span class="muted">Not checked</span>';
  const acts=b=>admin?`<div class="row-actions">${b.owned?`<button class="small-button" data-act="router-unblock" data-mac="${escapeHtml(b.mac)}">Unblock on router</button>`:'<span class="muted">Added outside app</span>'}<button class="small-button" data-act="router-forget" data-mac="${escapeHtml(b.mac)}">Forget</button></div>`:'<span class="muted">Admin only</span>';
  setHtml($('router-rows'), r.blocks.length?r.blocks.map(b=>`<tr><td>${escapeHtml(b.label||'—')}</td><td class="mono">${escapeHtml(b.mac)}</td><td>${escapeHtml(b.ip||'—')}</td><td>${on(b)}</td><td>${date(b.added_at)}</td><td>${acts(b)}</td></tr>`).join(''):'<tr><td colspan="6" class="empty-cell">No devices blocked on the router. Use Disconnect… on a device, then Block on router.</td></tr>');
  if (r.load_error && !renderRouter.warned) { toast(r.load_error,true); renderRouter.warned=true; }
}

/* ---------- actions ---------- */
async function startMonitor(target, interval=1000) {
  if (!state?.authorized) { toast('Confirm authorization on the Discovery page first.',true); navigate('discovery'); return; }
  if (await post('/api/monitor/start',{target,interval_ms:interval})) {
    const m=state.monitors.find(x=>x.target===target||x.ip===target); if (m) { selectedMonitor=m.ip; delete series[m.ip]; }
    navigate('monitor'); toast(`Live monitor started for ${target}.`);
  }
}
async function runPing() {
  await configure();
  if(!state?.authorized) return toast('Confirm authorization on the Discovery page first.',true);
  post('/api/ping',{target:$('target').value.trim(),count:Number($('count').value)});
}
function runAction(kind, el) {
  const ip=el.dataset.ip, label=node(ip)?.identity?.display||'';
  switch (kind) {
    case 'refresh': return post('/api/adapters/refresh',{});
    case 'goto': return navigate(el.dataset.view);
    case 'monitor': return startMonitor(ip);
    case 'view-monitor': case 'select-monitor': selectedMonitor=ip; hoverT=null; navigate('monitor'); renderMonitorPanel(); renderCharts(); return fetchSeries();
    case 'stop-monitor': return post('/api/monitor/stop',{ip});
    case 'remove-monitor': delete series[ip]; return post('/api/monitor/remove',{ip});
    case 'retest': $('target').value=ip; $('count').value=String(el.dataset.count||20); navigate('connectivity'); return runPing();
    case 'router': return openRouter();
    case 'trust': return adminThen(()=>post('/api/access/set',{ip,list:'allow',label}).then(ok=>ok&&toast(`${ip} is now trusted.`)));
    case 'block': return adminThen(()=>blockDialog(ip));
    case 'disconnect': return adminThen(()=>disconnectDialog(ip));
    case 'apply-rule': return adminThen(()=>post('/api/access/set',{ip,list:'block',label:state.access.entries.find(e=>e.ip===ip)?.label||'',firewall:true}));
    case 'remove': return adminThen(()=>post('/api/access/remove',{ip}).then(ok=>ok&&toast(`${ip} removed.`)));
    case 'unblock': return adminThen(()=>post('/api/access/remove',{ip}).then(ok=>ok&&toast(`${label||ip} unblocked.`)));
    case 'rename': return adminThen(()=>renameDialog(ip));
    case 'move': return adminThen(()=>post('/api/access/set',{ip,list:el.dataset.to,label:el.dataset.label}));
    case 'router-block': return adminThen(()=>routerBlock(ip, label));
    case 'router-reapply': return adminThen(()=>$('router-reapply').click());
    case 'router-unblock': return adminThen(()=>routerThen(async()=>{ if(!confirm(`Remove ${el.dataset.mac} from the router's blacklist? The device will be able to use the network again.`)) return; if (await post('/api/router/unblock',{mac:el.dataset.mac})) toast(`${el.dataset.mac} unblocked on the router.`); }));
    case 'router-forget': return adminThen(async()=>{ if(!confirm(`Forget ${el.dataset.mac}? This only removes it from the app's list; the router is not changed.`)) return; if (await post('/api/router/forget',{mac:el.dataset.mac})) toast("Removed from the app's list. The router was not changed."); });
    case 'fw-toggle': return adminThen(()=>post('/api/access/set',{ip,list:'block',label:el.dataset.label,firewall:el.dataset.on==='1'}));
  }
}
document.addEventListener('click',e=>{
  const act=e.target.closest('[data-act]'); if (act) { e.preventDefault(); return runAction(act.dataset.act, act); }
  const link=e.target.closest('[data-view-link]'); if (link) { e.preventDefault(); return navigate(link.dataset.viewLink); }
  const sel=e.target.closest('[data-select-node]'); if (sel) { selectedNode=sel.dataset.selectNode; renderMap(); renderDeviceTables(); $('map').scrollIntoView({behavior:'smooth',block:'center'}); return; }
  const mapNode=e.target.closest('.map-node'); if (mapNode) { selectedNode=mapNode.dataset.node; renderMap(); renderDeviceTables(); return; }
  if (e.target.closest('[data-close]') || e.target===$('modal')) closeModal();
});
document.addEventListener('keydown',e=>{
  if (e.key==='Escape' && !$('modal').hidden) closeModal();
  const mapNode=e.target.closest?.('.map-node'); if (mapNode && (e.key==='Enter'||e.key===' ')) { e.preventDefault(); selectedNode=mapNode.dataset.node; renderMap(); renderDeviceTables(); }
});
$('modal-close').addEventListener('click',closeModal);

/* Crosshair shared across the three monitor charts. */
['ch-ping','ch-jitter','ch-loss'].forEach(id=>{
  const svg=$(id);
  svg.addEventListener('pointermove',e=>{ const sc=svg._scale; if(!sc) return; const r=svg.getBoundingClientRect();
    const x=(e.clientX-r.left)/r.width*sc.W; hoverT=sc.x0+(Math.min(Math.max(x,sc.L),sc.W-sc.R)-sc.L)/(sc.W-sc.L-sc.R)*(sc.x1-sc.x0); renderCharts(); });
  svg.addEventListener('pointerleave',()=>{ hoverT=null; renderCharts(); });
});
window.addEventListener('resize',()=>{ renderCharts(); if(state) renderRunChart(state.latest); });

/* ---------- controls ---------- */
async function configure() {
  if(!$('adapter').value) return post('/api/configure',{adapter:null});
  await post('/api/configure',{adapter:Number($('adapter').value),authorized:$('authorized').checked});
}
$('nav').addEventListener('click',e=>{const link=e.target.closest('[data-view]');if(link){e.preventDefault();navigate(link.dataset.view)}});
document.querySelectorAll('[data-goto]').forEach(el=>el.addEventListener('click',()=>navigate(el.dataset.goto)));
window.addEventListener('hashchange',()=>navigate(location.hash.slice(1)||'dashboard'));
$('refresh').addEventListener('click',()=>{$('authorized').checked=false;post('/api/adapters/refresh',{})});
$('adapter').addEventListener('change',async()=>{if(state?.interfaces?.[$('adapter').value])$('subnet').value=state.interfaces[$('adapter').value].network;$('authorized').checked=false;await configure()});
$('authorized').addEventListener('change',configure);
$('discover').addEventListener('click',async()=>{await configure();if(!state?.authorized)return toast('Confirm authorization before discovery.',true);post('/api/discovery',{subnet:$('subnet').value.trim()})});
$('ping').addEventListener('click',runPing);
$('ping-live').addEventListener('click',()=>{const t=$('target').value.trim(); if(!t) return toast('Enter a target first.',true); startMonitor(t);});
$('mon-start').addEventListener('click',()=>{const t=$('mon-target').value.trim(); if(!t) return toast('Enter a target to monitor.',true); startMonitor(t, Number($('mon-interval').value));});
$('mon-router').addEventListener('click',()=>{const gw=state?.map?.gateway; if(!gw) return toast('Router address unknown. Refresh adapters first.',true); startMonitor(gw, Number($('mon-interval').value));});
$('mon-window').addEventListener('change',renderCharts);
$('admin-chip').addEventListener('click',()=>isAdmin()?navigate('access'):showLogin());
$('lock-signin').addEventListener('click',()=>showLogin());
$('sign-out').addEventListener('click',()=>post('/api/auth/logout',{}).then(ok=>ok&&toast('Signed out.')));
$('pw-change').addEventListener('click',async()=>{ if (await post('/api/auth/password',{current:$('pw-current').value,new:$('pw-new').value})) { $('pw-current').value='';$('pw-new').value='';toast('Password changed. Other sessions were signed out.'); }});
$('access-list').addEventListener('change',syncFirewallOption);
$('access-add').addEventListener('click',()=>adminThen(async()=>{
  const ip=$('access-ip').value.trim(), list=$('access-list').value;
  if(!ip) return toast('Enter an IPv4 address.',true);
  $('access-add').disabled=true;
  const ok=await post('/api/access/set',{ip,list,label:$('access-label').value,firewall:$('access-firewall').checked});
  $('access-add').disabled=false;
  if(ok){toast(`${ip} saved to the ${list==='allow'?'allowlist':'blocklist'}.`);$('access-ip').value='';$('access-label').value='';$('access-firewall').checked=false}
}));
document.addEventListener('change',e=>{
  if (e.target.matches('.row-check')) { const ip=e.target.dataset.check; e.target.checked?selected.add(ip):selected.delete(ip); renderDeviceTables(); }
  if (e.target.id==='select-all') { const ips=(state?.map?.nodes||[]).filter(n=>n.role!=='self').map(n=>n.ip); selected.clear(); if (e.target.checked) ips.forEach(ip=>selected.add(ip)); renderDeviceTables(); }
});
document.querySelectorAll('[data-bulk]').forEach(b=>b.addEventListener('click',()=>runBulk(b.dataset.bulk)));
$('identify').addEventListener('click',async()=>{
  await configure();
  if(!state?.authorized) { toast('Confirm authorization on the Discovery page first.',true); return navigate('discovery'); }
  if (await post('/api/identify',{})) toast('Identifying devices: one mDNS, NetBIOS and UPnP query each…');
});
$('fw-refresh').addEventListener('click',()=>post('/api/firewall/refresh',{}));
$('router-unlock').addEventListener('click',()=>adminThen(()=>routerUnlockDialog()));
$('router-lock').addEventListener('click',()=>post('/api/router/lock',{}).then(ok=>ok&&toast('Router controls locked. The password was forgotten.')));
$('router-detect').addEventListener('click',()=>adminThen(()=>routerBusy('router-detect',()=>post('/api/router/detect',{})).then(ok=>ok&&toast(state.router.supported?`Detected ${state.router.label} ${state.router.model}.`:'This router is not supported yet; manual steps only.',!state.router.supported))));
$('router-check').addEventListener('click',()=>adminThen(()=>routerThen(()=>routerBusy('router-check',()=>post('/api/router/check',{})).then(ok=>ok&&toast('Router checked.')))));
$('router-reapply').addEventListener('click',()=>adminThen(()=>routerThen(async()=>{
  if(!confirm("Add every device on the app's router blocklist to this router's blacklist? Entries already there are left as they are.")) return;
  if (await routerBusy('router-reapply',()=>post('/api/router/reapply',{}))) { const r=state.router_result||{}; toast(`Re-applied: ${r.added||0} added, ${r.already||0} already present${r.missing?.length?`, ${r.missing.length} not kept by the router`:''}.`, !!r.missing?.length); delete state.router_result; }
})));
$('fw-remove-all').addEventListener('click',()=>adminThen(()=>{if(confirm('Remove every Windows Firewall rule created by this app? Your lists are kept.'))post('/api/firewall/remove-all',{}).then(ok=>ok&&toast('Firewall rules removed.'))}));

navigate(location.hash.slice(1)||'dashboard');
sync(); setInterval(()=>{ sync(); if ($('view-monitor').classList.contains('active')) fetchSeries(); },1000);
