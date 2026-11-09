// Health check: is everything installed and working?
import { html, useState, useEffect, get, post, toast, toastError, useAppState, useJobFinished, Progress } from './lib.js';

const ICON = { ok: '✓', warn: '!', error: '✕' };

export function HealthPage({ onResult }) {
  const [checks, setChecks] = useState(null);
  const [busy, setBusy] = useState(false);
  const [claudeTest, setClaudeTest] = useState(null);
  const [modelJob, setModelJob] = useState(null);
  const st = useAppState();
  const job = st.jobs.find((j) => j.id === modelJob);

  const run = async () => {
    setBusy(true);
    try {
      const r = await get('/api/health');
      setChecks(r.checks);
      const bad = r.checks.some((c) => c.status === 'error'), warn = r.checks.some((c) => c.status === 'warn');
      onResult?.(bad ? 'bad' : warn ? 'warn' : null);
    } catch (e) { toastError(e); }
    setBusy(false);
  };
  useEffect(() => { run(); }, []);
  useJobFinished((j) => j.id === modelJob, (j) => { setModelJob(null); if (j.status === 'error') toast(j.error, 'error'); run(); });

  async function testClaude() {
    setClaudeTest({ running: true });
    try {
      const r = await post('/api/health/test-claude');
      setClaudeTest(r);
    } catch (e) { setClaudeTest({ ok: false, detail: e.message }); }
  }
  async function downloadModel() {
    try { const r = await post('/api/health/download-model'); setModelJob(r.job_id); } catch (e) { toastError(e); }
  }

  const bad = checks?.filter((c) => c.status === 'error').length || 0;
  return html`<div class="page" style="max-width:900px">
    <div class="page-head">
      <div class="grow stack tight">
        <h1>Health check</h1>
        <p class="muted">${checks == null ? 'Checking…' : bad ? `${bad} thing${bad > 1 ? 's' : ''} need${bad > 1 ? '' : 's'} fixing before you can clip.` : 'Everything Clipzeft needs is ready.'}</p>
      </div>
      <button class=${'btn' + (busy ? ' loading' : '')} onClick=${run} disabled=${busy}>Check again</button>
    </div>
    ${checks == null ? html`<div class="skeleton" style="height:360px"></div>` : html`<div class="panel checks">
      ${checks.map((c) => html`<div class="check-row" key=${c.id}>
        <span class=${'check-icon ' + c.status} aria-label=${c.status}>${ICON[c.status]}</span>
        <div class="stack tight" style="min-width:0">
          <b>${c.label}</b>
          <span class="small muted">${c.detail}</span>
          ${c.status !== 'ok' && c.fix ? html`<span class="small">Fix: ${c.fix.includes(' ') && !c.fix.includes('.') || c.fix.startsWith('brew') || c.fix.startsWith('curl') || c.fix.startsWith('./') ? html`<code class="cmd">${c.fix}</code>` : c.fix}</span>` : null}
          ${c.id === 'model' && job ? html`<div style="max-width:320px" class="stack tight"><span class="small muted">${job.message}</span><${Progress} value=${job.progress} indeterminate=${!job.progress} /></div>` : null}
          ${c.id === 'claude_login' && claudeTest && !claudeTest.running ? html`<span class=${'small'} style=${{ color: claudeTest.ok ? 'var(--accent)' : 'var(--danger)' }}>
            ${claudeTest.ok ? `Claude answered in ${claudeTest.seconds}s. Ready to find clips.` : claudeTest.detail}</span>` : null}
        </div>
        <div>
          ${c.action === 'download_model' ? html`<button class=${'btn sm primary' + (job ? ' loading' : '')} disabled=${!!job} onClick=${downloadModel}>Download model</button>` : null}
          ${c.action === 'test_claude' ? html`<button class=${'btn sm' + (claudeTest?.running ? ' loading' : '')} disabled=${claudeTest?.running} onClick=${testClaude}>Test Claude</button>` : null}
        </div>
      </div>`)}
    </div>`}
    <p class="help" style="margin-top:14px">Most fixes: open Terminal in the Clipzeft folder and run <code class="cmd">bash setup.sh</code> again.</p>
  </div>`;
}
