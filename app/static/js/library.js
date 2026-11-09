// Library: add videos (file, drag & drop, YouTube), the job queue, and your videos.
import {
  html, useState, useEffect, useRef, get, post, del, toast, toastError, useSettings, useAppState,
  useJobFinished, fmtDur, fmtAgo, Progress, ConfirmButton, navigate, ui, parseTime, byId,
} from './lib.js';
import { UpNext, ScheduleBoard } from './schedule.js';

const IDEAS = ['funny moments', 'big reactions', 'clutch plays', 'rage moments', 'memorable quotes', 'chat interactions'];

function uploadFile(file, opts, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/sources/upload?name=${encodeURIComponent(file.name)}&opts=${encodeURIComponent(JSON.stringify(opts))}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* ignore */ }
      xhr.status < 300 ? resolve(data) : reject(new Error(data.detail || 'The upload failed.'));
    };
    xhr.onerror = () => reject(new Error('The upload failed. Is the app still running?'));
    xhr.send(file);
  });
}

function AddPanel({ onAdded }) {
  const settings = useSettings();
  const [mode, setMode] = useState(ui.get('addMode', 'file'));
  const [campaign, setCampaign] = useState(null);
  const [prompt, setPrompt] = useState('');
  const [count, setCount] = useState(null);
  const [minLen, setMinLen] = useState(null);
  const [maxLen, setMaxLen] = useState(null);
  const [url, setUrl] = useState('');
  const [secA, setSecA] = useState('');
  const [secB, setSecB] = useState('');
  const [useChat, setUseChat] = useState(true);
  const [path, setPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [upload, setUpload] = useState(null);
  const [over, setOver] = useState(false);
  const fileInput = useRef();

  useEffect(() => {
    if (!settings) return;
    setCampaign((c) => c ?? settings.active_campaign);
    setCount((c) => c ?? settings.clip_defaults.count);
    setMinLen((c) => c ?? settings.clip_defaults.min_len);
    setMaxLen((c) => c ?? settings.clip_defaults.max_len);
    setUseChat(settings.clip_defaults.use_chat !== false);
  }, [settings]);

  // Drag a video anywhere on the page.
  const sendRef = useRef();
  sendRef.current = (files) => sendFiles(files);
  useEffect(() => {
    let depth = 0;
    const enter = (e) => { if (e.dataTransfer?.types?.includes('Files')) { depth++; setOver(true); e.preventDefault(); } };
    const leave = () => { depth = Math.max(0, depth - 1); if (!depth) setOver(false); };
    const overFn = (e) => { if (e.dataTransfer?.types?.includes('Files')) e.preventDefault(); };
    const drop = (e) => {
      depth = 0; setOver(false);
      if (!e.dataTransfer?.files?.length) return;
      e.preventDefault();
      sendRef.current([...e.dataTransfer.files]);
    };
    addEventListener('dragenter', enter); addEventListener('dragleave', leave);
    addEventListener('dragover', overFn); addEventListener('drop', drop);
    return () => {
      removeEventListener('dragenter', enter); removeEventListener('dragleave', leave);
      removeEventListener('dragover', overFn); removeEventListener('drop', drop);
    };
  }, []);

  const opts = () => ({ campaign_id: campaign, prompt, count: Number(count), min_len: Number(minLen), max_len: Number(maxLen) });
  const valid = () => {
    if (Number(minLen) >= Number(maxLen)) { toast('The shortest clip length must be less than the longest.', 'error'); return false; }
    return true;
  };

  async function sendFiles(files) {
    if (!valid()) return;
    for (const f of files) {
      setUpload({ name: f.name, p: 0 });
      try {
        await uploadFile(f, opts(), (p) => setUpload({ name: f.name, p }));
        toast(`Added ${f.name}`);
        onAdded();
      } catch (e) { toastError(e); }
    }
    setUpload(null);
  }

  async function chooseFile() {
    if (!valid()) return;
    setBusy(true);
    try {
      const r = await post('/api/pick-file');
      if (r.paths.length) {
        await post('/api/sources/path', { paths: r.paths, ...opts() });
        toast(r.paths.length > 1 ? `Added ${r.paths.length} videos` : 'Video added');
        onAdded();
      }
    } catch (e) { toastError(e); }
    setBusy(false);
  }

  async function addPath(e) {
    e.preventDefault();
    if (!path.trim() || !valid()) return;
    setBusy(true);
    try {
      await post('/api/sources/path', { path: path.trim(), ...opts() });
      setPath('');
      toast('Video added');
      onAdded();
    } catch (er) { toastError(er); }
    setBusy(false);
  }

  async function addYouTube(e) {
    e.preventDefault();
    if (!url.trim() || !valid()) return;
    const a = parseTime(secA), b = parseTime(secB);
    if (Number.isNaN(a) || Number.isNaN(b)) return toast('Write section times like 1:05:00.', 'error');
    setBusy(true);
    try {
      await post('/api/sources/youtube', { url: url.trim(), section_start: a, section_end: b, use_chat: useChat, ...opts() });
      setUrl(''); setSecA(''); setSecB('');
      toast('YouTube link added. Downloading…');
      onAdded();
    } catch (er) { toastError(er); }
    setBusy(false);
  }

  const setModeKeep = (m) => { setMode(m); ui.set('addMode', m); };
  const camp = byId(settings?.campaigns, campaign);
  const togglIdea = (idea) => setPrompt((p) => {
    const parts = p.split(',').map((s) => s.trim()).filter(Boolean);
    return (parts.includes(idea) ? parts.filter((x) => x !== idea) : [...parts, idea]).join(', ');
  });

  return html`<section class="panel add-panel" aria-label="Add a video">
    ${over ? html`<div class="drop-overlay"><div>Drop to add to your library</div></div>` : null}
    <div class="stack">
      <div class="row">
        <h3 class="grow">From a file or YouTube</h3>
        <div class="seg" role="group" aria-label="Source type">
          <button type="button" aria-pressed=${mode === 'file'} onClick=${() => setModeKeep('file')}>Video file</button>
          <button type="button" aria-pressed=${mode === 'youtube'} onClick=${() => setModeKeep('youtube')}>YouTube link</button>
        </div>
      </div>
      ${mode === 'file' ? html`
        <div class=${'dropzone' + (over ? ' over' : '')}>
          ${upload ? html`<div class="stack tight" style="width:100%;max-width:340px">
              <span class="small">Copying ${upload.name} into your library…</span>
              <${Progress} value=${upload.p} />
            </div>` : html`
            <span class="big">Drop a stream VOD here</span>
            <span class="small muted">MP4, MOV or MKV. Dropped files are copied into your library.</span>
            <div class="row">
              <button type="button" class=${'btn primary' + (busy ? ' loading' : '')} onClick=${chooseFile} disabled=${busy}>Choose video file…</button>
              <button type="button" class="btn ghost" onClick=${() => fileInput.current.click()}>Upload a copy…</button>
            </div>
            <span class="help">Choose video file uses it where it is, without copying.</span>`}
          <input ref=${fileInput} type="file" accept="video/*,.mkv" multiple hidden onChange=${(e) => { sendFiles([...e.target.files]); e.target.value = ''; }} />
        </div>
        <form class="row" onSubmit=${addPath}>
          <input type="text" placeholder="…or paste a file path, e.g. ~/Movies/stream.mp4" value=${path} onInput=${(e) => setPath(e.target.value)} aria-label="Video file path" />
          <button class="btn" disabled=${!path.trim() || busy}>Add</button>
        </form>` : html`
        <form class="stack" onSubmit=${addYouTube}>
          <label class="field"><span>YouTube link</span>
            <input type="url" required placeholder="https://www.youtube.com/watch?v=…" value=${url} onInput=${(e) => setUrl(e.target.value)} />
          </label>
          <div class="row wrap" style="align-items:flex-end">
            <label class="field"><span>Only download from</span><input class="time" type="text" placeholder="0:00:00" value=${secA} onInput=${(e) => setSecA(e.target.value)} /></label>
            <label class="field"><span>to</span><input class="time" type="text" placeholder="end" value=${secB} onInput=${(e) => setSecB(e.target.value)} /></label>
            <span class="help grow">Optional. Handy for 8-hour VODs.</span>
          </div>
          <label class="check small"><input type="checkbox" checked=${useChat} onChange=${(e) => setUseChat(e.target.checked)} />
            <span>Use the live chat replay to spot hype moments <span class="faint">(adds a minute or two)</span></span></label>
          ${camp?.approved_creators?.length ? html`<p class="help">Only paste footage you're allowed to clip. ${camp.name} approved creators: ${camp.approved_creators.join(', ')}.</p>` : null}
          <div><button class=${'btn primary' + (busy ? ' loading' : '')} disabled=${busy || !url.trim()}>Download and find clips</button></div>
        </form>`}
    </div>
    <div class="stack">
      <h3>Clip settings</h3>
      <div class="grid2">
        <label class="field"><span>Campaign</span>
          <select value=${campaign || ''} onChange=${(e) => setCampaign(e.target.value)}>
            ${(settings?.campaigns || []).map((c) => html`<option value=${c.id}>${c.name}</option>`)}
          </select>
        </label>
        <label class="field"><span>How many clips</span>
          <input type="number" min="1" max="30" value=${count ?? ''} onInput=${(e) => setCount(e.target.value)} />
        </label>
      </div>
      <div class="field">
        <span class="field-label">Clip length (seconds)</span>
        <div class="row">
          <input type="number" min="5" max="180" value=${minLen ?? ''} onInput=${(e) => setMinLen(e.target.value)} aria-label="Shortest clip length" />
          <span class="faint">to</span>
          <input type="number" min="5" max="180" value=${maxLen ?? ''} onInput=${(e) => setMaxLen(e.target.value)} aria-label="Longest clip length" />
        </div>
      </div>
      <label class="field"><span>What to look for <span class="faint">(optional)</span></span>
        <input type="text" placeholder="e.g. funny moments with chat" value=${prompt} onInput=${(e) => setPrompt(e.target.value)} />
      </label>
      <div class="chips">${IDEAS.map((i) => html`<button type="button" class="chip" aria-pressed=${prompt.split(',').map((s) => s.trim()).includes(i)} onClick=${() => togglIdea(i)}>${i}</button>`)}</div>
    </div>
  </section>`;
}

const STAGE_HINT = {
  Transcribing: 'Runs on your Mac. About 4 minutes per hour of video on an M5, longer on an M1.',
  'Finding clips': 'Usually 3–10 minutes for an hour of stream.',
};

function Queue() {
  const st = useAppState();
  const list = st.jobs.filter((j) => j.status === 'running' || j.status === 'queued' || j.status === 'error');
  if (!list.length) return null;
  const action = async (j, what) => {
    try { await post(`/api/jobs/${j.id}/${what}`); } catch (e) { toastError(e); }
  };
  return html`<section>
    <div class="section-title"><h2>Queue</h2><span class="faint small">One job at a time, so your Mac stays cool.</span></div>
    <div class="panel joblist">
      ${list.map((j) => html`<div class="jobrow" key=${j.id}>
        <div class="stack tight" style="min-width:0">
          <div class="row" style="min-width:0">
            <b class="ellipsis">${j.title || (j.kind === 'model' ? 'Whisper model' : 'Export')}</b>
            ${j.status === 'error' ? html`<span class="pill danger">Failed</span>` : j.status === 'queued' ? html`<span class="pill">Waiting</span>` : html`<span class="pill accent">${j.stage}</span>`}
          </div>
          ${j.status === 'error'
            ? html`<p class="small" style="color:var(--danger);white-space:pre-wrap">${j.error}</p>`
            : html`<span class="small muted">${j.message}${STAGE_HINT[j.stage] && j.status === 'running' ? html` <span class="faint">${STAGE_HINT[j.stage]}</span>` : null}</span>`}
        </div>
        <div>${j.status === 'running' ? html`<${Progress} value=${j.progress} indeterminate=${!j.progress} />` : null}</div>
        <div class="row">
          ${j.status === 'error' ? html`<button class="btn sm" onClick=${() => action(j, 'retry')}>Retry</button>
            <button class="btn sm ghost" onClick=${() => action(j, 'dismiss')}>Dismiss</button>` : html`<button class="btn sm ghost" onClick=${() => action(j, 'cancel')}>Cancel</button>`}
        </div>
      </div>`)}
    </div>
  </section>`;
}

function VideoRow({ s, onDelete }) {
  const settings = useSettings();
  const camp = byId(settings?.campaigns, s.campaign_id);
  const working = s.status === 'working' || s.status === 'queued';
  return html`<a class="video-row" href=${`#/v/${s.id}`}>
    ${s.thumb ? html`<img class="thumb" src=${`/api/sources/${s.id}/thumb`} alt="" loading="lazy" />` : html`<div class="thumb"></div>`}
    <div class="stack tight" style="min-width:0">
      <div class="row" style="min-width:0">
        <span class="title ellipsis">${s.title}</span>
        ${camp ? html`<span class="pill">${camp.name}</span>` : null}
        ${s.warnings?.length ? html`<span class="pill warn" title=${s.warnings.join('\n')}>Check footage</span>` : null}
      </div>
      <div class="stats">
        ${s.channel ? html`<span>${s.channel}</span>` : null}
        ${s.duration ? html`<span class="mono">${fmtDur(s.duration)}</span>` : null}
        <span>added ${fmtAgo(s.created_at)}</span>
      </div>
      ${working && s.job ? html`<div class="row small muted"><div style="width:140px"><${Progress} value=${s.job.progress} indeterminate=${!s.job.progress} /></div><span class="ellipsis">${s.job.status === 'queued' ? 'Waiting in the queue' : s.job.message}</span></div>`
        : s.status === 'error' ? html`<span class="small" style="color:var(--danger)">${(s.error || 'Something went wrong').split('\n')[0]}</span>`
        : html`<div class="stats"><span><b>${s.clips}</b> clips</span><span><b>${s.approved}</b> approved</span><span><b>${s.exported}</b> exported</span></div>`}
    </div>
    <div class="row" onClick=${(e) => e.preventDefault()}>
      <${ConfirmButton} class="btn ghost sm" confirmText="Delete video?" title="Remove from library" onConfirm=${() => onDelete(s)}>Delete<//>
    </div>
  </a>`;
}

export function LibraryPage() {
  const settings = useSettings();
  const [sources, setSources] = useState(null);
  const [exports, setExports] = useState([]);
  const load = () => get('/api/sources').then((r) => setSources(r.sources)).catch(toastError);
  const loadExports = () => get('/api/exports').then((r) => setExports(r.exports)).catch(toastError);
  useEffect(() => { load(); loadExports(); }, []);
  useJobFinished((j) => ['process', 'analyze'].includes(j.kind), load);
  useJobFinished((j) => j.kind === 'export', () => { load(); loadExports(); });
  const st = useAppState();
  const anyRunning = st.jobs.some((j) => ['process', 'analyze'].includes(j.kind) && j.status === 'running');
  useEffect(() => { if (!anyRunning) return; const i = setInterval(load, 3000); return () => clearInterval(i); }, [anyRunning]);
  const remove = async (s) => {
    try { await del(`/api/sources/${s.id}`); toast(`Removed ${s.title}`); load(); } catch (e) { toastError(e); }
  };
  return html`<div class="page">
    <${UpNext} exports=${exports} settings=${settings} onChange=${loadExports} />
    <${ScheduleBoard} exports=${exports} settings=${settings} onChange=${loadExports} />
    <div class="section-title"><h2>Add a video</h2></div>
    <${AddPanel} onAdded=${load} />
    <${Queue} />
    <div class="section-title"><h2>Your videos</h2></div>
    ${sources == null ? html`<div class="panel"><div class="skeleton" style="height:84px;margin:12px"></div></div>`
      : sources.length === 0 ? html`<div class="panel empty">
          <h3>No videos yet</h3>
          <p>Add a stream VOD above. Clipzeft transcribes it on your Mac, asks Claude for the best moments, and lists them here for you to review, style and export.</p>
        </div>`
      : html`<div class="panel videos">${sources.map((s) => html`<${VideoRow} key=${s.id} s=${s} onDelete=${remove} />`)}</div>`}
  </div>`;
}
