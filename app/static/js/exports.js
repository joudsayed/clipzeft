// Exports + post log: copy post text, mark as posted, the 30-minute Content Rewards timer.
import {
  html, useState, useEffect, get, post, patch, del, toast, toastError, useSettings, useAppState, useJobFinished,
  fmtTime, fmtDur, fmtDay, fmtClock, copyText, ConfirmButton, useNow, byId, Heading, navigate, Progress,
} from './lib.js';

function Countdown({ post: p }) {
  const st = useAppState();
  const now = useNow(1000) + (st.clockSkew || 0);
  if (p.submitted_at) return html`<span class="pill accent">Submitted ${fmtClock(p.submitted_at)}</span>`;
  if (!p.submit_by) return html`<span class="pill">No timer</span>`;
  const left = p.submit_by - now;
  if (left < 0) return html`<span class="pill danger">Window closed ${fmtClock(p.submit_by)}</span>`;
  return html`<span class=${'pill ' + (left < 300 ? 'warn' : 'accent')}>Submit within <b class="countdown">${fmtTime(left)}</b></span>`;
}

function PostEntry({ p, onChange }) {
  const [url, setUrl] = useState(p.url || '');
  const save = async (changes) => {
    try { await patch(`/api/posts/${p.id}`, changes); onChange(); } catch (e) { toastError(e); }
  };
  return html`<div class="post-entry">
    <div class="row wrap" style="min-width:0"><b>${p.platform || 'Posted'}</b><span class="muted">${fmtDay(p.posted_at)} ${fmtClock(p.posted_at)}</span><${Countdown} post=${p} /></div>
    <${ConfirmButton} class="btn ghost sm" confirmText="Remove?" onConfirm=${async () => { await del(`/api/posts/${p.id}`); onChange(); }}>✕<//>
    <form class="row" style="grid-column:1/-1" onSubmit=${(e) => { e.preventDefault(); save({ url }); toast('Link saved'); }}>
      <input type="url" placeholder="Paste the post link" value=${url} onInput=${(e) => setUrl(e.target.value)} aria-label="Post link" />
      ${url !== (p.url || '') ? html`<button class="btn sm">Save</button>` : url ? html`<button type="button" class="btn sm" onClick=${() => { copyText(url); toast('Link copied'); }}>Copy</button>` : null}
    </form>
    <label class="check small" style="grid-column:1/-1"><input type="checkbox" checked=${!!p.submitted_at} onChange=${(e) => save({ submitted: e.target.checked })} />
      <span>Submitted to Content Rewards</span></label>
  </div>`;
}

function ExportRow({ x, settings, onChange }) {
  const camp = byId(settings?.campaigns, x.campaign_id);
  const [playing, setPlaying] = useState(false);
  const [platformPick, setPlatform] = useState(null);
  const platform = platformPick ?? (settings?.platforms?.[0] || 'TikTok');
  const [url, setUrl] = useState('');
  const [showForm, setShowForm] = useState(false);
  async function markPosted(e) {
    e.preventDefault();
    try {
      await post('/api/posts', { export_id: x.id, platform, url });
      setUrl(''); setShowForm(false);
      toast('Timer started: submit to Content Rewards within 30 minutes');
      onChange();
    } catch (er) { toastError(er); }
  }
  return html`<div class="export-row">
    ${playing && x.exists ? html`<video class="export-video" style="grid-row:span 2" src=${`/api/exports/${x.id}/video`} controls autoplay onEnded=${() => setPlaying(false)}></video>`
      : html`<button class="poster" onClick=${() => setPlaying(true)} aria-label="Play ${x.heading}" title=${x.exists ? 'Play' : 'File missing'}>
          ${x.poster_path ? html`<img class="poster" src=${`/api/exports/${x.id}/poster`} alt="" loading="lazy" />` : null}
        </button>`}
    <div class="stack tight" style="min-width:0">
      <b class="heading-txt"><${Heading} text=${x.heading || 'Untitled'} /></b>
      <div class="stats"><span>${x.source_title}</span><span class="mono">${fmtDur(x.duration)}</span>${camp ? html`<span class="pill">${camp.name}</span>` : null}<span>${fmtClock(x.created_at)}</span>
        ${x.scheduled_at && !x.posts.length ? html`<span class="pill accent">Scheduled ${fmtDay(x.scheduled_at)}, ${fmtClock(x.scheduled_at)}</span>` : null}</div>
      <span class="small faint ellipsis mono" title=${x.path}>${x.file_name}</span>
      ${!x.exists ? html`<span class="pill danger" style="align-self:flex-start">File moved or deleted</span>` : null}
      <div class="posttext" style="margin-top:4px">${x.post_text}</div>
      <div class="row wrap">
        <button class="btn sm primary" onClick=${() => { copyText(x.post_text); toast('Post text copied'); }}>Copy post text</button>
        <button class="btn sm" disabled=${!x.exists} onClick=${() => post(`/api/exports/${x.id}/reveal`).catch(toastError)}>Show in Finder</button>
        <a class="btn sm ghost" href=${`#/v/${x.source_id}/${x.clip_id}`}>Edit clip</a>
        <${ConfirmButton} class="btn sm ghost" confirmText="Remove from list?" onConfirm=${async () => { await del(`/api/exports/${x.id}`); onChange(); }}>Remove<//>
      </div>
    </div>
    <div class="post-box">
      ${x.posts.map((p) => html`<${PostEntry} key=${p.id} p=${p} onChange=${onChange} />`)}
      ${showForm || !x.posts.length ? html`<form class="stack tight" onSubmit=${markPosted}>
        <select value=${platform} onChange=${(e) => setPlatform(e.target.value)} aria-label="Platform">${(settings?.platforms || []).map((a) => html`<option value=${a}>${a}</option>`)}</select>
        <input type="url" placeholder="Post link (you can add it later)" value=${url} onInput=${(e) => setUrl(e.target.value)} />
        <button class="btn">Mark as posted, start 30-min timer</button>
      </form>` : html`<button class="btn sm ghost" style="align-self:flex-start" onClick=${() => setShowForm(true)}>Posted somewhere else too…</button>`}
    </div>
  </div>`;
}

function PostLog({ settings }) {
  const [posts, setPosts] = useState(null);
  const load = () => get('/api/posts').then((r) => setPosts(r.posts)).catch(toastError);
  useEffect(() => { load(); }, []);
  if (!posts) return html`<div class="skeleton" style="height:200px"></div>`;
  if (!posts.length) return html`<div class="panel empty"><h3>No posts logged yet</h3><p>When you post a clip, press “Mark as posted” on it in the Clips tab. It shows up here with its link and whether you submitted it to Content Rewards.</p></div>`;
  return html`<div class="panel table-wrap"><table class="log">
    <thead><tr><th>Posted</th><th>Clip</th><th>Platform</th><th>Campaign</th><th>Link</th><th>Content Rewards</th></tr></thead>
    <tbody>${posts.map((p) => html`<tr key=${p.id}>
      <td class="mono">${fmtDay(p.posted_at)} ${fmtClock(p.posted_at)}</td>
      <td><${Heading} text=${p.heading || ''} /></td>
      <td>${p.platform}</td>
      <td>${byId(settings?.campaigns, p.campaign_id)?.name || ''}</td>
      <td>${p.url ? html`<a href=${p.url} target="_blank" rel="noopener">Open</a>` : html`<span class="faint">none</span>`}</td>
      <td><${Countdown} post=${p} /></td>
    </tr>`)}</tbody>
  </table></div>`;
}

export function ExportsPage({ tab }) {
  const settings = useSettings();
  const [list, setList] = useState(null);
  const load = () => get('/api/exports').then((r) => setList(r.exports)).catch(toastError);
  useEffect(() => { load(); }, []);
  useJobFinished((j) => j.kind === 'export', load);
  const st = useAppState();
  const exporting = st.jobs.find((j) => j.kind === 'export' && ['running', 'queued'].includes(j.status));

  const groups = [];
  for (const x of list || []) {
    const day = fmtDay(x.created_at);
    if (!groups.length || groups[groups.length - 1].day !== day) groups.push({ day, items: [] });
    groups[groups.length - 1].items.push(x);
  }
  return html`<div class="page">
    <div class="page-head">
      <h1 class="grow">Exports</h1>
      <div class="seg" role="tablist">
        <button role="tab" aria-pressed=${tab !== 'log'} onClick=${() => navigate('#/exports')}>Clips</button>
        <button role="tab" aria-pressed=${tab === 'log'} onClick=${() => navigate('#/exports/log')}>Post log</button>
      </div>
      <button class="btn" onClick=${() => post('/api/open-folder', { which: 'exports' })}>Open export folder</button>
    </div>
    ${exporting ? html`<div class="panel panel-pad stack tight" style="margin-bottom:16px"><span class="small">${exporting.status === 'queued' ? 'Export waiting for the current job…' : exporting.message}</span><div style="max-width:360px"><${Progress} value=${exporting.progress} indeterminate=${!exporting.progress} /></div></div>` : null}
    ${tab === 'log' ? html`<${PostLog} settings=${settings} />`
      : list == null ? html`<div class="skeleton" style="height:240px"></div>`
      : !list.length ? html`<div class="panel empty"><h3>Nothing exported yet</h3><p>Approve clips on a video's review screen, then press Export approved. Finished MP4s and their post text show up here.</p><a class="btn" href="#/">Go to Library</a></div>`
      : groups.map((g) => html`<section key=${g.day}>
          <div class="section-title"><h2>${g.day}</h2><span class="faint small">${g.items.length} clip${g.items.length > 1 ? 's' : ''}</span></div>
          <div class="panel export-list">${g.items.map((x) => html`<${ExportRow} key=${x.id} x=${x} settings=${settings} onChange=${load} />`)}</div>
        </section>`)}
  </div>`;
}

