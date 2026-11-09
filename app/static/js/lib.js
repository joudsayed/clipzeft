// Shared helpers: Preact + htm, API calls, formatting, toasts, app state, routing.
import {
  h, html, render, Component, createContext, useState, useReducer, useEffect, useLayoutEffect,
  useRef, useMemo, useCallback, useContext,
} from '/static/vendor/preact-htm.module.js';

export {
  h, html, render, Component, createContext, useState, useReducer, useEffect, useLayoutEffect,
  useRef, useMemo, useCallback, useContext,
};

// ---------------------------------------------------------------- API
export async function api(method, url, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers['content-type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(url, opts);
  } catch {
    throw new Error("Can't reach Clipzeft. Is the terminal window that runs it still open?");
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      msg = Array.isArray(j.detail) ? j.detail.map((d) => d.msg).join(', ') : (j.detail || msg);
    } catch { /* not json */ }
    const e = new Error(msg);
    e.status = res.status;
    throw e;
  }
  const ct = res.headers.get('content-type') || '';
  return ct.includes('application/json') ? res.json() : res;
}
export const get = (u) => api('GET', u);
export const post = (u, b = {}) => api('POST', u, b);
export const patch = (u, b) => api('PATCH', u, b);
export const put = (u, b) => api('PUT', u, b);
export const del = (u) => api('DELETE', u);

// ---------------------------------------------------------------- formatting
export function fmtTime(sec, tenths = false) {
  if (sec == null || isNaN(sec)) return '–';
  const neg = sec < 0;
  sec = Math.abs(sec);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const ss = tenths ? s.toFixed(1).padStart(4, '0') : String(Math.floor(s)).padStart(2, '0');
  return (neg ? '-' : '') + (h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`);
}
export function fmtDur(sec) {
  if (sec == null) return '–';
  if (sec < 90) return `${sec.toFixed(1)}s`;
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(Math.floor(sec % 60)).padStart(2, '0')}s`;
}
export function fmtClock(ts) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
export function fmtDay(ts) {
  const d = new Date(ts * 1000), today = new Date();
  const y = new Date(); y.setDate(today.getDate() - 1);
  const t = new Date(); t.setDate(today.getDate() + 1);
  if (d.toDateString() === today.toDateString()) return 'Today';
  if (d.toDateString() === t.toDateString()) return 'Tomorrow';
  if (d.toDateString() === y.toDateString()) return 'Yesterday';
  return d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
}
export function fmtAgo(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return fmtDay(ts);
}
export function parseTime(str) {
  if (str == null || String(str).trim() === '') return null;
  const parts = String(str).trim().split(':').map(Number);
  if (parts.some((p) => isNaN(p))) return NaN;
  return parts.reduce((acc, p) => acc * 60 + p, 0);
}
/** Heading text with *accent* words -> preact nodes */
export function Heading({ text }) {
  const parts = String(text || '').split(/(\*[^*]+\*)/g).filter(Boolean);
  return parts.map((p) => (p.startsWith('*') && p.endsWith('*') ? html`<em class="accent">${p.slice(1, -1)}</em>` : p));
}
export const plainHeading = (t) => String(t || '').replace(/\*/g, '');
export function scoreClass(s) { return s >= 75 ? 'hi' : s >= 55 ? 'mid' : 'lo'; }

/** Same rule as render.post_text: the campaign's hashtags are always added. */
export function postText(caption, campaign) {
  const text = (caption || '').trim();
  const present = new Set(text.split(/\s+/).filter((t) => t.startsWith('#')).map((t) => t.toLowerCase()));
  const tags = (campaign?.hashtags || []).map((t) => t.trim()).filter(Boolean)
    .map((t) => (t.startsWith('#') ? t : '#' + t)).filter((t) => !present.has(t.toLowerCase()));
  return (text + (text && tags.length ? '\n\n' : '') + tags.join(' ')).trim();
}

// ---------------------------------------------------------------- toasts
let toasts = [];
const toastSubs = new Set();
export function toast(msg, kind = 'ok', ms = 3800) {
  const id = Math.random().toString(36).slice(2);
  toasts = [...toasts, { id, msg, kind }];
  toastSubs.forEach((f) => f(toasts));
  setTimeout(() => { toasts = toasts.filter((t) => t.id !== id); toastSubs.forEach((f) => f(toasts)); }, kind === 'error' ? Math.max(ms, 7000) : ms);
}
export const toastError = (e) => toast(e?.message || String(e), 'error');
export function Toasts() {
  const [list, set] = useState(toasts);
  useEffect(() => { toastSubs.add(set); return () => toastSubs.delete(set); }, []);
  return html`<div class="toasts" role="status" aria-live="polite">
    ${list.map((t) => html`<div class=${'toast ' + t.kind} key=${t.id}>${t.msg}</div>`)}
  </div>`;
}

// ---------------------------------------------------------------- app state (polled)
let appState = { jobs: [], timers: [], now: Date.now() / 1000, ok: true };
const stateSubs = new Set();
export async function refreshState() {
  try {
    const s = await get('/api/state');
    appState = { ...s, ok: true, clockSkew: s.now - Date.now() / 1000 };
  } catch {
    appState = { ...appState, ok: false };
  }
  stateSubs.forEach((f) => f(appState));
  return appState;
}
export function useAppState() {
  const [s, set] = useState(appState);
  useEffect(() => { stateSubs.add(set); return () => stateSubs.delete(set); }, []);
  return s;
}
setInterval(refreshState, 1500);
refreshState();

/** Calls fn when a job for this source (or matching filter) finishes. */
export function useJobFinished(filter, fn) {
  const st = useAppState();
  const seen = useRef(new Map());
  useEffect(() => {
    for (const j of st.jobs) {
      if (!filter(j)) continue;
      const prev = seen.current.get(j.id);
      if (prev && prev !== j.status && ['done', 'error', 'cancelled'].includes(j.status)) fn(j);
      seen.current.set(j.id, j.status);
    }
  }, [st]);
}

// ---------------------------------------------------------------- settings store
let settingsCache = null;
let metaCache = null;
const settingsSubs = new Set();
export async function loadSettings(force = false) {
  if (!settingsCache || force) settingsCache = await get('/api/settings');
  settingsSubs.forEach((f) => f(settingsCache));
  return settingsCache;
}
export async function saveSettings(next) {
  settingsCache = await put('/api/settings', next);
  settingsSubs.forEach((f) => f(settingsCache));
  return settingsCache;
}
export function useSettings() {
  const [s, set] = useState(settingsCache);
  useEffect(() => {
    settingsSubs.add(set);
    if (!settingsCache) loadSettings().catch(toastError);
    return () => settingsSubs.delete(set);
  }, []);
  return s;
}
export async function loadMeta(force = false) {
  if (!metaCache || force) metaCache = await get('/api/meta');
  return metaCache;
}
export function useMeta() {
  const [m, set] = useState(metaCache);
  useEffect(() => { loadMeta().then(set).catch(toastError); }, []);
  return m;
}
export const byId = (list, id) => (list || []).find((x) => x.id === id);

// ---------------------------------------------------------------- routing
function parseHash() {
  const p = (location.hash || '#/').slice(1).split('/').filter(Boolean);
  if (p[0] === 'v' && p[1]) return { name: 'review', id: p[1], clip: p[2] || null };
  if (p[0] === 'exports') return { name: 'exports', tab: p[1] || 'clips' };
  if (p[0] === 'settings') return { name: 'settings', section: p[1] || 'campaigns' };
  if (p[0] === 'health') return { name: 'health' };
  return { name: 'library' };
}
export function useRoute() {
  const [r, set] = useState(parseHash());
  useEffect(() => {
    const f = () => set(parseHash());
    addEventListener('hashchange', f);
    return () => removeEventListener('hashchange', f);
  }, []);
  return r;
}
export function navigate(hash, replace = false) {
  if (replace) history.replaceState(null, '', hash);
  else location.hash = hash;
  if (replace) dispatchEvent(new HashChangeEvent('hashchange'));
}

// ---------------------------------------------------------------- misc hooks
export function useDebounced(fn, ms = 400) {
  const t = useRef(null);
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => () => clearTimeout(t.current), []);
  return useCallback((...args) => {
    clearTimeout(t.current);
    t.current = setTimeout(() => latest.current(...args), ms);
  }, [ms]);
}
export function useNow(ms = 1000) {
  const [n, set] = useState(Date.now() / 1000);
  useEffect(() => { const i = setInterval(() => set(Date.now() / 1000), ms); return () => clearInterval(i); }, [ms]);
  return n;
}
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove();
  }
}
export const ui = {
  get(k, d) { try { const v = localStorage.getItem('ch:' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('ch:' + k, JSON.stringify(v)); } catch { /* private mode */ } },
};
export const isTyping = (e) => {
  const t = e.target;
  return t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
};
/** Two-step confirm button: first click arms, second click runs. */
export function ConfirmButton({ onConfirm, children, confirmText = 'Click again to confirm', class: cls = 'btn danger sm', title }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => { if (!armed) return; const t = setTimeout(() => setArmed(false), 3500); return () => clearTimeout(t); }, [armed]);
  return html`<button type="button" class=${cls} title=${title} onClick=${(e) => { e.stopPropagation(); e.preventDefault(); if (armed) { setArmed(false); onConfirm(); } else setArmed(true); }}>${armed ? confirmText : children}</button>`;
}
export function Progress({ value, indeterminate }) {
  const pct = Math.round((value || 0) * 100);
  return html`<div class=${'bar' + (indeterminate ? ' indeterminate' : '')} role="progressbar" aria-valuenow=${pct} aria-valuemin="0" aria-valuemax="100"><i style=${{ width: pct + '%' }}></i></div>`;
}
