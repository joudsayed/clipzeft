// App shell: top bar (navigation, current job, submission timers) + page routing.
import { html, render, useState, useEffect, useAppState, useRoute, Toasts, get, fmtTime, Progress, useNow } from './lib.js';
import { LibraryPage } from './library.js';
import { ReviewPage } from './review.js';
import { ExportsPage } from './exports.js';
import { SettingsPage } from './settings.js';
import { HealthPage } from './health.js';
import { UpdateBar } from './update.js';

const KIND_LABEL = { process: 'Processing', analyze: 'Finding clips', export: 'Exporting', preview: 'Preview', model: 'Model download' };

function JobChip() {
  const st = useAppState();
  const running = st.jobs.find((j) => j.status === 'running');
  const queued = st.jobs.filter((j) => j.status === 'queued').length;
  if (!st.ok) return html`<span class="pill danger" title="The app's terminal window may have been closed">Disconnected</span>`;
  if (!running) return queued ? html`<span class="pill">${queued} waiting</span>` : null;
  const href = running.source_id ? `#/v/${running.source_id}` : running.kind === 'export' ? '#/exports' : '#/';
  return html`<a class="jobchip" href=${href} title=${running.message}>
    <${Progress} value=${running.progress} indeterminate=${!running.progress} />
    <span class="ellipsis">${KIND_LABEL[running.kind] || 'Working'}: ${running.message || running.stage}</span>
    ${queued ? html`<span class="faint">+${queued}</span>` : null}
  </a>`;
}

function Timers() {
  const st = useAppState();
  const now = useNow(1000) + (st.clockSkew || 0);
  const open = (st.timers || []).filter((t) => !t.submitted_at);
  return open.slice(0, 2).map((t) => {
    const left = t.submit_by - now;
    const cls = left < 0 ? 'over' : left < 300 ? 'late' : '';
    return html`<a key=${t.id} class=${'timerchip ' + cls} href="#/exports" title="Submit this post's link to Content Rewards">
      <span>Submit ${t.platform}</span>
      <b class="mono">${left < 0 ? 'late' : fmtTime(left)}</b>
    </a>`;
  });
}

function App() {
  const route = useRoute();
  const [healthIssue, setHealthIssue] = useState(null);
  useEffect(() => {
    get('/api/health').then((r) => {
      const bad = r.checks.some((c) => c.status === 'error');
      const warn = r.checks.some((c) => c.status === 'warn');
      setHealthIssue(bad ? 'bad' : warn ? 'warn' : null);
    }).catch(() => {});
  }, []);
  const navItem = (name, href, label, extra) => html`<a href=${href} aria-current=${route.name === name ? 'page' : null}>${label}${extra}</a>`;
  let page;
  if (route.name === 'review') page = html`<${ReviewPage} key=${route.id} id=${route.id} clipParam=${route.clip} />`;
  else if (route.name === 'exports') page = html`<${ExportsPage} tab=${route.tab} />`;
  else if (route.name === 'settings') page = html`<${SettingsPage} section=${route.section} />`;
  else if (route.name === 'health') page = html`<${HealthPage} onResult=${setHealthIssue} />`;
  else page = html`<${LibraryPage} />`;
  return html`<div class="app">
    <header class="topbar">
      <a class="wordmark" href="#/" aria-label="Clipzeft home"><b>Clip<span>zeft</span></b></a>
      <nav class="nav" aria-label="Main">
        ${navItem('library', '#/', 'Library')}
        ${navItem('exports', '#/exports', 'Exports')}
        ${navItem('settings', '#/settings', 'Settings')}
        ${navItem('health', '#/health', 'Health', healthIssue ? html`<i class=${'dot ' + (healthIssue === 'bad' ? 'bad' : '')} aria-label="needs attention"></i>` : null)}
      </nav>
      <div class="top-status"><${JobChip} /><${Timers} /></div>
    </header>
    <${UpdateBar} />
    <main class="main" id="main">${page}</main>
    <${Toasts} />
  </div>`;
}

render(html`<${App} />`, document.getElementById('root'));
