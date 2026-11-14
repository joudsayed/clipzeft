// Updates: the "new version" bar under the top bar, and Settings → Updates.
import { html, useState, useEffect, get, post, toastError, fmtAgo, fmtDay, Progress } from './lib.js';

// ---------------------------------------------------------------- shared store
let info = null;
let phase = 'idle'; // idle | updating | restarting | stuck
const subs = new Set();
const emit = () => subs.forEach((f) => f({ info, phase }));

export async function loadUpdate() {
  try { info = await get('/api/update'); emit(); } catch { /* app offline; the job chip already says so */ }
  return info;
}
export async function checkUpdate() {
  info = { ...(info || {}), checking: true }; emit();
  try { info = await post('/api/update/check'); } catch (e) { toastError(e); await loadUpdate(); }
  emit();
  return info;
}
export async function applyUpdate() {
  const from = info?.current?.sha;
  phase = 'updating'; emit();
  try {
    await post('/api/update/apply');
  } catch (e) {
    phase = 'idle'; emit(); toastError(e); loadUpdate();
    return;
  }
  phase = 'restarting'; emit();
  // The server replaces itself; wait until the new code answers, then reload the page onto it.
  const started = Date.now();
  const tick = async () => {
    try {
      const r = await fetch('/api/update', { cache: 'no-store' });
      if (r.ok) {
        const j = await r.json();
        if (j.current?.sha && j.current.sha !== from) { location.reload(); return; }
      }
    } catch { /* restarting */ }
    if (Date.now() - started > 90000) { phase = 'stuck'; emit(); return; }
    setTimeout(tick, 1000);
  };
  setTimeout(tick, 1500);
}
export function useUpdate() {
  const [s, set] = useState({ info, phase });
  useEffect(() => { subs.add(set); return () => subs.delete(set); }, []);
  return s;
}

loadUpdate();
setInterval(loadUpdate, 10 * 60 * 1000);

const DISMISS_KEY = 'clipzeft.update.dismissed';
const getDismissed = () => { try { return localStorage.getItem(DISMISS_KEY); } catch { return null; } };
const setDismissed = (v) => { try { localStorage.setItem(DISMISS_KEY, v); } catch { /* private window */ } };

const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;

function Changes({ list, behind }) {
  return html`<ul class="update-changes">
    ${list.map((c, i) => html`<li key=${i}>${c}</li>`)}
    ${behind > list.length ? html`<li class="faint">and ${behind - list.length} more</li>` : null}
  </ul>`;
}

function Working({ phase }) {
  if (phase === 'stuck') {
    return html`<span>Clipzeft hasn't come back yet. Check its Terminal window, or run <code class="cmd">bash start.sh</code> again.</span>`;
  }
  return html`<span class="row" style="gap:12px"><span>${phase === 'updating' ? 'Downloading the update…' : 'Restarting Clipzeft. This page reloads by itself.'}</span>
    <span style="width:120px"><${Progress} indeterminate=${true} /></span></span>`;
}

// ---------------------------------------------------------------- bar under the top bar
export function UpdateBar() {
  const { info: u, phase: ph } = useUpdate();
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useState(getDismissed());
  if (ph !== 'idle') return html`<div class="update-bar" role="status"><${Working} phase=${ph} /></div>`;
  if (!u?.available || hidden === u.latest?.sha) return null;
  return html`<div class="update-bar" role="region" aria-label="Update available">
    <div class="update-row">
      <span class="update-dot" aria-hidden="true"></span>
      <span class="grow"><b>A new version of Clipzeft is ready.</b> <span class="muted">${plural(u.behind, 'change')}${u.latest ? `, from ${fmtDay(u.latest.date)}` : ''}</span></span>
      ${u.changes?.length ? html`<button class="btn sm ghost" aria-expanded=${open} onClick=${() => setOpen(!open)}>${open ? 'Hide changes' : "See what's new"}</button>` : null}
      ${u.blocker ? html`<a class="btn sm" href="#/settings/updates">Why can't it update?</a>`
        : html`<button class="btn sm primary" onClick=${applyUpdate}>Update and restart</button>`}
      <button class="btn sm ghost icon" title="Hide until the next version" aria-label="Hide until the next version"
        onClick=${() => { setDismissed(u.latest?.sha || ''); setHidden(u.latest?.sha || ''); }}>✕</button>
    </div>
    ${open ? html`<${Changes} list=${u.changes} behind=${u.behind} />` : null}
  </div>`;
}

// ---------------------------------------------------------------- Settings → Updates
export function UpdatesSection({ draft, set, Tog }) {
  const { info: u, phase: ph } = useUpdate();
  useEffect(() => { loadUpdate(); }, []);
  if (!u) return html`<div class="skeleton" style="height:160px"></div>`;
  return html`<div class="stack">
    <div class="panel panel-pad stack">
      <div class="row wrap" style="align-items:flex-start;gap:16px">
        <div class="grow stack tight">
          <b>${u.available ? 'An update is ready' : u.error ? "Couldn't check for updates" : 'Clipzeft is up to date'}</b>
          <span class="small muted">
            ${u.current ? html`This copy: version <span class="mono">${u.current.sha}</span> from ${fmtDay(u.current.date)}. ` : null}
            ${u.checking ? 'Checking…' : u.checked_at ? `Last checked ${fmtAgo(u.checked_at)}.` : 'Not checked yet.'}
          </span>
          ${u.error ? html`<span class="small" style="color:var(--warn)">${u.error}</span>` : null}
        </div>
        <button class=${'btn' + (u.checking ? ' loading' : '')} disabled=${u.checking || ph !== 'idle'} onClick=${checkUpdate}>Check now</button>
        ${u.available && !u.blocker ? html`<button class=${'btn primary' + (ph !== 'idle' ? ' loading' : '')} disabled=${ph !== 'idle'} onClick=${applyUpdate}>Update and restart</button>` : null}
      </div>
      ${ph !== 'idle' ? html`<div class="small"><${Working} phase=${ph} /></div>` : null}
      ${u.available && u.changes?.length ? html`<div class="stack tight"><span class="small muted">What's new (${plural(u.behind, 'change')})</span><${Changes} list=${u.changes} behind=${u.behind} /></div>` : null}
      ${u.blocker ? html`<div class="banner"><span>${u.blocker}</span></div>` : null}
    </div>
    <div class="panel panel-pad stack">
      <${Tog} label="Check for updates automatically" value=${draft.check_updates} onChange=${(v) => set(['check_updates'], v)}
        help="Every few hours Clipzeft asks GitHub whether there's a newer version. Nothing about you or your clips is sent. Updating keeps your videos, clips and settings." />
    </div>
  </div>`;
}
