// Review: the clip list, the live 9:16 preview + trimmer, and the Text / Style inspector.
import {
  html, useState, useEffect, useRef, useMemo, get, post, patch, toast, toastError, useSettings, useMeta, loadSettings,
  useAppState, useJobFinished, useDebounced, fmtTime, fmtDur, Heading, plainHeading, scoreClass, postText,
  Progress, ui, isTyping, byId, navigate,
} from './lib.js';
import { Player } from './preview.js';
import { Timeline } from './timeline.js';
import { CropEditor } from './crop.js';

const EMOJIS = ['😂', '😭', '💀', '🔥', '😱', '🤯', '😤', '👀', '🙏', '🤝', '❤️', '🏆', '⚡', '🎯', '😳', '🫡'];

function mergeStyle(style, changes) {
  const s = { ...(style || {}) };
  for (const [k, v] of Object.entries(changes || {})) { if (v === null) delete s[k]; else s[k] = v; }
  return s;
}

// ------------------------------------------------------------------ clip list
function ClipList({ clips, selId, onSelect, filter, setFilter, onStatus }) {
  const counts = {
    all: clips.length,
    approved: clips.filter((c) => c.status === 'approved').length,
    pending: clips.filter((c) => c.status === 'pending').length,
    rejected: clips.filter((c) => c.status === 'rejected').length,
  };
  const shown = clips.filter((c) => filter === 'all' || c.status === filter);
  return html`<aside class="col col-left" aria-label="Clips">
    <div class="col-head">
      <div class="seg" role="group" aria-label="Filter clips" style="align-self:flex-start">
        ${[['all', 'All'], ['pending', 'New'], ['approved', 'Approved'], ['rejected', 'Rejected']].map(([k, l]) => html`
          <button type="button" aria-pressed=${filter === k} onClick=${() => setFilter(k)}>${l}<span class="count">${counts[k]}</span></button>`)}
      </div>
    </div>
    <div class="scroll">
      ${shown.length === 0 ? html`<div class="empty small"><p>${filter === 'all' ? 'No clips yet.' : 'Nothing here.'}</p></div>` : null}
      <div class="cliplist">
        ${shown.map((c) => html`<button type="button" key=${c.id} class=${'clipitem ' + c.status} aria-current=${c.id === selId ? 'true' : null} onClick=${() => onSelect(c.id)}>
          <div class=${'score ' + scoreClass(c.score)} title="Claude's score out of 100">${c.score}<small><i style=${{ width: c.score + '%' }}></i></small></div>
          <div style="min-width:0">
            <div class="heading-txt"><${Heading} text=${c.heading || 'Untitled clip'} /></div>
            <div class="clipmeta">
              <i class=${'status-dot ' + c.status}></i>
              <span class="mono">${fmtTime(c.start)}</span><span>·</span><span class="mono">${fmtDur(c.end - c.start)}</span>
              ${c.status !== 'pending' ? html`<span>· ${c.status}</span>` : null}
            </div>
          </div>
        </button>`)}
      </div>
    </div>
    <div class="col-head small faint" style="border-top:1px solid var(--line);border-bottom:0">
      <span><span class="kbd">A</span> approve <span class="kbd">X</span> reject <span class="kbd">↑</span><span class="kbd">↓</span> move <span class="kbd">Space</span> play <span class="kbd">I</span>/<span class="kbd">O</span> set start/end</span>
    </div>
  </aside>`;
}

// ------------------------------------------------------------------ text tab
function TextTab({ source, clip, words, time, onClip, reloadWords, campaign, ctl, bumpRev }) {
  const [heading, setHeading] = useState(clip.heading || '');
  const [caption, setCaption] = useState(clip.caption || '');
  const [sel, setSel] = useState(null);
  const [wordText, setWordText] = useState('');
  const [find, setFind] = useState('');
  const [repl, setRepl] = useState('');
  useEffect(() => { setHeading(clip.heading || ''); setCaption(clip.caption || ''); setSel(null); }, [clip.id]);
  const saveHeading = useDebounced((v) => onClip({ heading: v }), 450);
  const saveCaption = useDebounced((v) => onClip({ caption: v }, { quiet: true }), 600);

  const inClip = words.filter((w) => w.e > clip.start && w.s < clip.end);
  const before = words.filter((w) => w.e <= clip.start).slice(-6);
  const after = words.filter((w) => w.s >= clip.end).slice(0, 6);
  const selected = words.find((w) => w.i === sel);
  useEffect(() => { if (selected) setWordText(selected.hidden ? selected.o : selected.t); }, [sel, selected?.t]);

  async function saveWord(edit) {
    try {
      await patch(`/api/sources/${source.id}/words`, { edits: edit });
      await reloadWords();
      bumpRev();
    } catch (e) { toastError(e); }
  }
  const commitWord = () => {
    if (!selected) return;
    const t = wordText.trim();
    if (!t) return saveWord({ [selected.i]: '' });
    saveWord({ [selected.i]: t === selected.o ? null : t });
  };
  const setEmoji = (em) => {
    const next = { ...(clip.emojis || {}) };
    if (!em || next[selected.i] === em) delete next[selected.i]; else next[selected.i] = em;
    onClip({ emojis: next });
  };
  const moveSel = (dir) => {
    const list = [...before, ...inClip, ...after];
    const idx = list.findIndex((w) => w.i === sel);
    const n = list[idx + dir];
    if (n) { setSel(n.i); ctl.seek(n.s); }
  };
  async function replaceAll(e) {
    e.preventDefault();
    try {
      const r = await post(`/api/sources/${source.id}/replace`, { find, replace: repl });
      toast(r.replaced ? `Replaced ${r.replaced} word${r.replaced > 1 ? 's' : ''} in this video` : `No “${find}” found`);
      if (r.replaced) { await reloadWords(); bumpRev(); }
    } catch (er) { toastError(er); }
  }

  const wordBtn = (w, out) => {
    const playing = time != null && time >= w.s && time < w.e;
    const cls = ['word', out ? 'out' : '', w.edited ? 'edited' : '', w.hidden ? 'hidden-word' : '', sel === w.i ? 'selected' : playing ? 'playing' : ''].join(' ');
    const em = clip.emojis?.[w.i];
    return html`<button type="button" key=${w.i} class=${cls} onClick=${() => { setSel(w.i); ctl.seek(w.s); }} title=${w.edited ? `Originally “${w.o}”` : ''}>${w.t || w.o}${em ? html`<span class="emo">${em}</span>` : null}</button>`;
  };
  const tags = (campaign?.hashtags || []).filter(Boolean);
  const finalText = postText(caption, campaign);

  return html`<div class="inspector-body">
    ${clip.reason ? html`<p class="reason"><b>Why Claude picked it:</b> ${clip.reason}</p>` : null}
    <label class="field"><span>Heading</span>
      <input type="text" value=${heading} maxlength="90" onInput=${(e) => { setHeading(e.target.value); saveHeading(e.target.value); }} />
      <span class="help">Wrap words in *stars* to colour them. Keep it short; it sits on top of the video.</span>
    </label>

    <div class="field">
      <span class="field-label">Caption words</span>
      <div class="words" role="list">
        ${before.map((w) => wordBtn(w, true))}
        ${inClip.length ? inClip.map((w) => wordBtn(w, false)) : html`<span class="faint small">No speech in this clip.</span>`}
        ${after.map((w) => wordBtn(w, true))}
      </div>
      ${selected ? html`<div class="word-editor">
        <form class="row" onSubmit=${(e) => { e.preventDefault(); commitWord(); }} style="grid-column:1/-1">
          <input type="text" value=${wordText} onInput=${(e) => setWordText(e.target.value)} aria-label="Word text" autofocus />
          <button class="btn sm primary">Save</button>
          <button type="button" class="btn sm ghost icon" title="Previous word" onClick=${() => moveSel(-1)}>‹</button>
          <button type="button" class="btn sm ghost icon" title="Next word" onClick=${() => moveSel(1)}>›</button>
        </form>
        <div class="row wrap" style="grid-column:1/-1">
          <button type="button" class="btn sm" onClick=${() => saveWord({ [selected.i]: selected.hidden ? null : '' })}>${selected.hidden ? 'Show word' : 'Hide word'}</button>
          ${selected.edited ? html`<button type="button" class="btn sm ghost" onClick=${() => saveWord({ [selected.i]: null })}>Undo edit</button>` : null}
          <span class="spacer"></span>
          <button type="button" class="btn sm ghost" onClick=${() => onClip({ start: Math.max(0, selected.s - 0.08) })}>Start here</button>
          <button type="button" class="btn sm ghost" onClick=${() => onClip({ end: selected.e + 0.2 })}>End here</button>
        </div>
        <div class="emoji-pick" style="grid-column:1/-1" role="group" aria-label="Emoji pop on this word">
          ${EMOJIS.map((em) => html`<button type="button" aria-pressed=${clip.emojis?.[selected.i] === em} onClick=${() => setEmoji(em)}>${em}</button>`)}
          ${clip.emojis?.[selected.i] ? html`<button type="button" class="btn sm ghost" onClick=${() => setEmoji(null)}>No emoji</button>` : null}
        </div>
      </div>` : html`<span class="help">Click a word to fix it, hide it, add an emoji pop, or start/end the clip there. Fixes apply to every clip from this video.</span>`}
    </div>

    <details>
      <summary class="small muted" style="cursor:pointer">Find and replace in this video</summary>
      <form class="row" style="margin-top:8px" onSubmit=${replaceAll}>
        <input type="text" placeholder="valorent" value=${find} onInput=${(e) => setFind(e.target.value)} aria-label="Find" />
        <span class="faint">→</span>
        <input type="text" placeholder="Valorant" value=${repl} onInput=${(e) => setRepl(e.target.value)} aria-label="Replace with" />
        <button class="btn sm" disabled=${!find.trim()}>Replace</button>
      </form>
    </details>

    <label class="field"><span>Post caption</span>
      <textarea rows="3" value=${caption} onInput=${(e) => { setCaption(e.target.value); saveCaption(e.target.value); }}></textarea>
    </label>
    <div class="field">
      <span class="field-label">Post text <span class="faint">(${tags.length ? `${tags.join(' ')} always added` : 'no required hashtags'})</span></span>
      <div class="posttext">${finalText.split(/(\s+)/).map((t) => (t.startsWith('#') ? html`<span class="tag">${t}</span>` : t))}</div>
    </div>
  </div>`;
}

// ------------------------------------------------------------------ style tab
function LayoutIcon({ kind }) {
  if (kind === 'split') return html`<svg viewBox="0 0 32 56" aria-hidden="true"><rect x="0.5" y="0.5" width="31" height="22" rx="2" fill="var(--accent-soft)" stroke="var(--accent)"/><rect x="0.5" y="24" width="31" height="31.5" rx="2" fill="var(--second-soft)" stroke="var(--second)"/></svg>`;
  if (kind === 'blur') return html`<svg viewBox="0 0 32 56" aria-hidden="true"><rect x="0.5" y="0.5" width="31" height="55" rx="2" fill="var(--raised-hover)" stroke="var(--line-strong)"/><rect x="0.5" y="19" width="31" height="18" fill="var(--accent-soft)" stroke="var(--accent)"/></svg>`;
  return html`<svg viewBox="0 0 32 56" aria-hidden="true"><rect x="0.5" y="0.5" width="31" height="55" rx="2" fill="var(--accent-soft)" stroke="var(--accent)"/></svg>`;
}

function Slider({ label, value, min, max, step, onChange, fmt = (v) => v }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  return html`<label class="field"><span>${label}</span>
    <div class="slider-row"><input type="range" min=${min} max=${max} step=${step} value=${v}
      onInput=${(e) => setV(Number(e.target.value))} onChange=${(e) => onChange(Number(e.target.value))} /><output>${fmt(v)}</output></div></label>`;
}

function StyleTab({ source, clip, clips, settings, meta, campaign, onClip, onSource, openCrop }) {
  const st = clip.style || {};
  const layoutId = st.layout || source.layout_id || campaign?.layout || 'center';
  const layout = byId(settings.layouts, layoutId) || byId(settings.layouts, 'center') || settings.layouts[0];
  const capId = st.caption_style || campaign?.caption_style;
  const cap = { ...(byId(settings.caption_styles, capId) || settings.caption_styles[0]), ...(st.caption_overrides || {}) };
  const headId = st.heading_style || campaign?.heading_style;
  const head = { ...(byId(settings.heading_styles, headId) || settings.heading_styles[0]), ...(st.heading_overrides || {}) };
  const ed = settings.edit_defaults;
  const trim = st.trim_silence ?? ed.trim_silence;
  const zoom = st.auto_zoom ?? ed.auto_zoom;
  const sfx = st.emoji_sfx ?? ed.emoji_sfx ?? '';
  const capOv = (k, v) => onClip({ style: { caption_overrides: { ...(st.caption_overrides || {}), [k]: v } } });
  const headOv = (k, v) => onClip({ style: { heading_overrides: { ...(st.heading_overrides || {}), [k]: v } } });

  async function layoutForAll() {
    try {
      await onSource({ layout_id: layout.id });
      await post('/api/clips/bulk-style', { clip_ids: clips.map((c) => c.id), style: { layout: null } });
      onClip({ style: { layout: null } });
      toast(`Every clip from this video now uses “${layout.name}”`);
    } catch (e) { toastError(e); }
  }
  const [finding, setFinding] = useState(false);
  async function findFacecam() {
    setFinding(true);
    try {
      const r = await post(`/api/sources/${source.id}/facecam`);
      if (r.layout_id) {
        await loadSettings(true);
        await post('/api/clips/bulk-style', { clip_ids: clips.map((c) => c.id), style: { layout: null } });
        onClip({ style: { layout: null } }, { reload: true });
        toast('Found the facecam. Every clip from this video now uses a split layout; check it with Edit crop….');
      } else {
        toast(r.reason || 'No facecam found in this video.', 'error', 6000);
      }
    } catch (e) { toastError(e); }
    setFinding(false);
  }
  async function styleForAll() {
    const ids = clips.filter((c) => c.status === 'approved' && c.id !== clip.id).map((c) => c.id);
    if (!ids.length) return toast('Approve some other clips first.', 'error');
    const copy = { ...st };
    delete copy.zooms;
    try {
      await post('/api/clips/bulk-style', { clip_ids: ids, style: { ...copy, layout: copy.layout ?? null } });
      toast(`Copied this style to ${ids.length} approved clip${ids.length > 1 ? 's' : ''}`);
      onClip({}, { reload: true });
    } catch (e) { toastError(e); }
  }

  return html`<div class="inspector-body">
    <div class="field">
      <div class="row"><span class="field-label grow">Layout</span>
        <button class=${'btn sm ghost' + (finding ? ' loading' : '')} disabled=${finding} onClick=${findFacecam}
          title="Find the streamer's facecam and use a split layout (facecam on top, gameplay below)">Find facecam</button>
        <button class="btn sm ghost" onClick=${() => openCrop(layout)}>Edit crop…</button>
        <button class="btn sm ghost" onClick=${() => openCrop(null)}>New layout…</button>
      </div>
      <div class="layout-cards" role="group" aria-label="Layout">
        ${settings.layouts.map((l) => html`<button type="button" class="layout-card" aria-pressed=${l.id === layout.id}
            onClick=${() => onClip({ style: { layout: l.id } })}><${LayoutIcon} kind=${l.kind} /><span>${l.name}</span></button>`)}
      </div>
      ${layout.id !== source.layout_id ? html`<button class="btn sm ghost" style="align-self:flex-start" onClick=${layoutForAll}>Use “${layout.name}” for every clip from this video</button>` : null}
    </div>

    <hr class="divider" />
    <div class="stack">
      <div class="row"><h3 class="grow">Captions</h3>
        <label class="toggle small"><input type="checkbox" checked=${st.captions_on !== false} onChange=${(e) => onClip({ style: { captions_on: e.target.checked ? null : false } })} />On</label>
      </div>
      <label class="field"><span>Style</span>
        <select value=${capId} onChange=${(e) => onClip({ style: { caption_style: e.target.value, caption_overrides: null } })}>
          ${settings.caption_styles.map((c) => html`<option value=${c.id}>${c.name}</option>`)}
        </select>
      </label>
      <div class="grid2">
        <${Slider} label="Size" value=${cap.size} min="40" max="160" step="2" onChange=${(v) => capOv('size', v)} fmt=${(v) => v + 'px'} />
        <${Slider} label="Height on screen" value=${cap.position} min="0.3" max="0.85" step="0.01" onChange=${(v) => capOv('position', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
      </div>
      <div class="grid2">
        <label class="field"><span>Words at a time</span>
          <select value=${cap.max_words} onChange=${(e) => capOv('max_words', Number(e.target.value))}>${[1, 2, 3, 4, 5, 6].map((n) => html`<option value=${n}>${n}</option>`)}</select>
        </label>
        ${cap.highlight === 'box' ? html`<label class="field"><span>Box colour</span>
          <input type="color" value=${cap.box_color} onChange=${(e) => capOv('box_color', e.target.value.toUpperCase())} />
        </label>` : html`<label class="field"><span>Current word colour</span>
          <input type="color" value=${cap.active_color} onChange=${(e) => capOv('active_color', e.target.value.toUpperCase())} />
        </label>`}
      </div>
      ${st.caption_overrides ? html`<button class="btn sm ghost" style="align-self:flex-start" onClick=${() => onClip({ style: { caption_overrides: null } })}>Reset to “${cap.name}” defaults</button>` : null}
    </div>

    <hr class="divider" />
    <div class="stack">
      <h3>Heading</h3>
      <label class="field"><span>Style</span>
        <select value=${headId} onChange=${(e) => onClip({ style: { heading_style: e.target.value, heading_overrides: null } })}>
          ${settings.heading_styles.map((c) => html`<option value=${c.id}>${c.name}</option>`)}
        </select>
      </label>
      <div class="grid2">
        <${Slider} label="Size" value=${head.size} min="36" max="100" step="2" onChange=${(v) => headOv('size', v)} fmt=${(v) => v + 'px'} />
        <${Slider} label="Height on screen" value=${head.position} min="0.05" max="0.5" step="0.01" onChange=${(v) => headOv('position', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
      </div>
      <label class="field"><span>Show heading</span>
        <select value=${String(head.duration || 0)} onChange=${(e) => headOv('duration', Number(e.target.value))}>
          <option value="0">For the whole clip</option><option value="3">First 3 seconds</option><option value="5">First 5 seconds</option><option value="8">First 8 seconds</option>
        </select>
      </label>
    </div>

    <hr class="divider" />
    <div class="stack">
      <h3>Edits</h3>
      <label class="toggle"><input type="checkbox" checked=${trim} onChange=${(e) => onClip({ style: { trim_silence: e.target.checked } })} />
        <span>Cut dead air <span class="faint small">(pauses in talking)</span></span></label>
      ${trim ? html`<${Slider} label="Cut pauses longer than" value=${st.silence_gap ?? ed.silence_gap} min="0.4" max="2" step="0.1" onChange=${(v) => onClip({ style: { silence_gap: v } })} fmt=${(v) => v.toFixed(1) + 's'} />` : null}
      <label class="toggle"><input type="checkbox" checked=${zoom} onChange=${(e) => onClip({ style: { auto_zoom: e.target.checked } })} />
        <span>Punch-in zoom on big reactions <span class="faint small">(loudest moments)</span></span></label>
      <label class="field"><span>Sound on emoji pops</span>
        <select value=${sfx} onChange=${(e) => onClip({ style: { emoji_sfx: e.target.value } })}>
          <option value="">No sound</option>
          ${(meta?.sfx || []).map((f) => html`<option value=${f}>${f}</option>`)}
        </select>
        <span class="help">Uses your own sound files from the SFX folder. ${meta?.sfx?.length ? '' : 'It’s empty right now.'} <a href="#" onClick=${(e) => { e.preventDefault(); post('/api/open-folder', { which: 'sfx' }); }}>Open SFX folder</a></span>
      </label>
    </div>
    <button class="btn" onClick=${styleForAll}>Copy this style to all approved clips</button>
  </div>`;
}

// ------------------------------------------------------------------ export dialog
function ExportDialog({ source, clips, campaign, settings, onClose }) {
  const dlg = useRef();
  const approved = clips.filter((c) => c.status === 'approved');
  const [pick, setPick] = useState(() => new Set(approved.map((c) => c.id)));
  const [ticks, setTicks] = useState(() => new Set());
  const [jobId, setJobId] = useState(null);
  const st = useAppState();
  const job = st.jobs.find((j) => j.id === jobId);
  const checklist = campaign?.checklist || [];
  const required = settings.export.require_checklist !== false;
  const allTicked = checklist.every((_, i) => ticks.has(i));
  useEffect(() => { dlg.current.showModal(); }, []);
  const toggle = (set, setter, v) => { const n = new Set(set); n.has(v) ? n.delete(v) : n.add(v); setter(n); };
  async function go() {
    try {
      const r = await post('/api/export', { clip_ids: approved.filter((c) => pick.has(c.id)).map((c) => c.id) });
      setJobId(r.job_id);
    } catch (e) { toastError(e); }
  }
  return html`<dialog ref=${dlg} onClose=${onClose} style="width:620px">
    <div class="dialog-head"><h2 class="grow">Export clips</h2><button class="btn ghost icon" aria-label="Close" onClick=${() => dlg.current.close()}>✕</button></div>
    <div class="dialog-body stack">
      ${!jobId ? html`
        ${approved.length === 0 ? html`<div class="banner"><p>Approve clips first (press <span class="kbd">A</span> on a clip).</p></div>` : html`
          <div class="stack tight">
            ${approved.map((c) => html`<label class="check"><input type="checkbox" checked=${pick.has(c.id)} onChange=${() => toggle(pick, setPick, c.id)} />
              <span class="grow"><b><${Heading} text=${c.heading} /></b> <span class="faint mono small">${fmtDur(c.end - c.start)}</span></span></label>`)}
          </div>`}
        ${(source.warnings || []).map((w) => html`<div class="banner"><p>${w}</p></div>`)}
        ${checklist.length ? html`<div class="stack tight">
          <h3>${campaign.name} rules</h3>
          ${checklist.map((item, i) => html`<label class="check"><input type="checkbox" checked=${ticks.has(i)} onChange=${() => toggle(ticks, setTicks, i)} /><span>${item}</span></label>`)}
        </div>` : null}
        <p class="help">Files go to ${settings.export_dir} as 1080×1920 MP4s, each with a .txt of its post text.</p>` : html`
        <div class="stack">
          ${job?.status === 'done' ? html`<div class="banner info"><p>Done. ${pick.size} clip${pick.size > 1 ? 's' : ''} exported.</p></div>`
            : job?.status === 'error' ? html`<div class="banner error"><p style="white-space:pre-wrap">${job.error}</p></div>`
            : html`<div class="stack tight"><span class="small muted">${job?.status === 'queued' ? 'Waiting for the current job to finish…' : job?.message || 'Starting…'}</span><${Progress} value=${job?.progress} indeterminate=${!job?.progress} /></div>`}
        </div>`}
    </div>
    <div class="dialog-foot">
      ${!jobId ? html`
        <span class="help grow">${required && checklist.length && !allTicked ? 'Tick every rule to export.' : ''}</span>
        <button class="btn ghost" onClick=${() => dlg.current.close()}>Cancel</button>
        <button class="btn primary" disabled=${!pick.size || (required && !allTicked)} onClick=${go}>Export ${pick.size} clip${pick.size === 1 ? '' : 's'}</button>`
      : html`<span class="grow"></span>
        ${job?.status === 'done' ? html`<button class="btn" onClick=${() => post('/api/open-folder', { which: 'exports' })}>Show in Finder</button>
          <button class="btn primary" onClick=${() => { dlg.current.close(); navigate('#/exports'); }}>Go to Exports</button>`
        : html`<button class="btn ghost" onClick=${() => dlg.current.close()}>Close</button>`}`}
    </div>
  </dialog>`;
}

// ------------------------------------------------------------------ find more
function FindMore({ source, onDone }) {
  const [open, setOpen] = useState(false);
  const [prompt, setPrompt] = useState(source.prompt || '');
  const [count, setCount] = useState(5);
  const [busy, setBusy] = useState(false);
  async function go(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await post(`/api/sources/${source.id}/analyze`, { prompt, count: Number(count) });
      toast('Asking Claude for more clips…');
      setOpen(false);
      onDone();
    } catch (er) { toastError(er); }
    setBusy(false);
  }
  return html`<div style="position:relative">
    <button class="btn" aria-expanded=${open} onClick=${() => setOpen(!open)}>Find more clips</button>
    ${open ? html`<form class="panel panel-pad stack" onSubmit=${go} style="position:absolute;right:0;top:38px;width:340px;z-index:var(--z-dropdown);box-shadow:var(--shadow-float);border:0">
      <label class="field"><span>What to look for</span><input type="text" value=${prompt} placeholder="e.g. rage moments" onInput=${(e) => setPrompt(e.target.value)} /></label>
      <label class="field"><span>How many more</span><input type="number" min="1" max="20" value=${count} onInput=${(e) => setCount(e.target.value)} /></label>
      <p class="help">Clips that overlap ones you already have are skipped.</p>
      <div class="row"><span class="spacer"></span><button type="button" class="btn ghost" onClick=${() => setOpen(false)}>Cancel</button><button class=${'btn primary' + (busy ? ' loading' : '')}>Find clips</button></div>
    </form>` : null}
  </div>`;
}

function PreviewDialog({ clipId, onClose }) {
  const dlg = useRef();
  useEffect(() => { dlg.current.showModal(); }, []);
  return html`<dialog ref=${dlg} onClose=${onClose}>
    <div class="dialog-head"><h2 class="grow">Exact preview</h2><button class="btn ghost icon" aria-label="Close" onClick=${() => dlg.current.close()}>✕</button></div>
    <div class="dialog-body"><video src=${`/api/clips/${clipId}/preview.mp4?t=${Date.now()}`} controls autoplay style="height:min(76vh,800px);aspect-ratio:9/16;display:block;border-radius:8px;background:#000"></video>
      <p class="help" style="margin-top:8px">A quick half-resolution render through the real export pipeline.</p></div>
  </dialog>`;
}

// ------------------------------------------------------------------ processing state
function Processing({ source, onRetry }) {
  const st = useAppState();
  const job = st.jobs.find((j) => j.source_id === source.id && ['process', 'analyze'].includes(j.kind) && ['running', 'queued', 'error'].includes(j.status)) || source.job;
  return html`<div class="page"><div class="panel panel-pad stack" style="max-width:640px;margin:40px auto">
    <h1>${source.title}</h1>
    ${source.status === 'error' ? html`
      <div class="banner error"><p style="white-space:pre-wrap">${source.error}</p></div>
      <div class="row"><button class="btn primary" onClick=${onRetry}>Retry</button><a class="btn ghost" href="#/">Back to library</a></div>` : html`
      <p class="muted">${job?.status === 'queued' ? 'Waiting for the current job to finish.' : job?.message || 'Getting started…'}</p>
      <${Progress} value=${job?.progress} indeterminate=${!job?.progress} />
      <p class="help">Steps: download (YouTube only) → read the video → transcribe on your Mac → measure loudness and chat → ask Claude for clips. Finished steps are saved, so you can close the app and it picks up where it left off.</p>`}
  </div></div>`;
}

// ------------------------------------------------------------------ page
export function ReviewPage({ id, clipParam }) {
  const settings = useSettings();
  const meta = useMeta();
  const [data, setData] = useState(null);
  const [selId, setSelId] = useState(clipParam || ui.get('sel:' + id, null));
  const [filter, setFilterRaw] = useState(ui.get('filter', 'all'));
  const [rev, setRev] = useState(0);
  const [time, setTime] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [safe, setSafe] = useState(ui.get('safe', false));
  const [loop, setLoop] = useState(ui.get('loop', true));
  const [tab, setTabRaw] = useState(ui.get('tab', 'text'));
  const [crop, setCrop] = useState(undefined);
  const [exporting, setExporting] = useState(false);
  const [previewJob, setPreviewJob] = useState(null);
  const [previewOpen, setPreviewOpen] = useState(null);
  const [words, setWords] = useState([]);
  const [loud, setLoud] = useState(null);
  const [drag, setDrag] = useState(null);
  const ctl = useRef({}).current;
  const setFilter = (f) => { setFilterRaw(f); ui.set('filter', f); };
  const setTab = (t) => { setTabRaw(t); ui.set('tab', t); };

  const load = () => get(`/api/sources/${id}`).then((d) => {
    setData(d);
    if (d.clips.length && !d.clips.some((c) => c.id === selId)) setSelId(d.clips[0].id);
  }).catch((e) => { toastError(e); if (e.status === 404) navigate('#/'); });
  useEffect(() => { load(); }, [id]);
  useJobFinished((j) => j.source_id === id && ['process', 'analyze'].includes(j.kind), (j) => {
    load();
    if (j.status === 'done' && j.kind === 'analyze') toast(j.message || 'New clips added');
  });
  useJobFinished((j) => j.id === previewJob, (j) => {
    setPreviewJob(null);
    if (j.status === 'done') setPreviewOpen(j.payload?.clip_id); else if (j.status === 'error') toast(j.error, 'error');
  });
  useEffect(() => { if (selId) ui.set('sel:' + id, selId); }, [selId]);

  const source = data?.source;
  const clips = data?.clips || [];
  const clip0 = clips.find((c) => c.id === selId) || clips[0];
  const clip = clip0 && drag && drag.id === clip0.id ? { ...clip0, start: drag.start, end: drag.end } : clip0;
  const campaign = byId(settings?.campaigns, source?.campaign_id) || settings?.campaigns?.[0];

  // Words + loudness around the selected clip.
  const range = clip0 ? [Math.max(0, Math.floor(clip0.start - 40)), Math.ceil(clip0.end + 40)] : null;
  const reloadWords = async () => {
    if (!range) return;
    const r = await get(`/api/sources/${id}/words?start=${range[0]}&end=${range[1]}`);
    setWords(r.words);
  };
  useEffect(() => {
    if (!range || !data?.has_transcript) return;
    reloadWords().catch(toastError);
    get(`/api/sources/${id}/signals?start=${range[0]}&end=${range[1]}`).then(setLoud).catch(() => setLoud(null));
  }, [clip0?.id, range?.[0], range?.[1], data?.has_transcript]);

  async function updateClip(changes, opts = {}) {
    if (!clip0) return;
    const cid = clip0.id;
    if (Object.keys(changes).length) {
      setData((d) => ({ ...d, clips: d.clips.map((c) => (c.id === cid ? { ...c, ...changes, style: changes.style ? mergeStyle(c.style, changes.style) : c.style } : c)) }));
      try {
        const c = await patch(`/api/clips/${cid}`, changes);
        setData((d) => ({ ...d, clips: d.clips.map((x) => (x.id === cid ? c : x)) }));
        if (!opts.quiet) setRev((r) => r + 1);
      } catch (e) { toastError(e); load(); }
    }
    if (opts.reload) load();
  }
  async function updateSource(changes) {
    const s = await patch(`/api/sources/${id}`, changes);
    setData((d) => ({ ...d, source: { ...d.source, ...s } }));
    setRev((r) => r + 1);
  }
  const setStatus = (c, status) => {
    const target = c.status === status ? 'pending' : status;
    setData((d) => ({ ...d, clips: d.clips.map((x) => (x.id === c.id ? { ...x, status: target } : x)) }));
    patch(`/api/clips/${c.id}`, { status: target }).catch((e) => { toastError(e); load(); });
  };
  const shown = clips.filter((c) => filter === 'all' || c.status === filter);
  const step = (dir) => {
    const list = shown.length ? shown : clips;
    setSelId((cur) => {  // functional update so fast key presses don't use a stale selection
      const i = list.findIndex((c) => c.id === cur);
      const n = list[Math.min(list.length - 1, Math.max(0, (i < 0 ? 0 : i) + dir))];
      return n ? n.id : cur;
    });
  };

  // Keyboard shortcuts.
  useEffect(() => {
    const onKey = (e) => {
      if (isTyping(e) || e.metaKey || e.ctrlKey || document.querySelector('dialog[open]')) return;
      const k = e.key.toLowerCase();
      if (k === ' ') { e.preventDefault(); ctl.toggle?.(); }
      else if (k === 'arrowdown' || k === 'j') { e.preventDefault(); step(1); }
      else if (k === 'arrowup' || k === 'k') { e.preventDefault(); step(-1); }
      else if (k === 'a' && clip0) setStatus(clip0, 'approved');
      else if (k === 'x' && clip0) setStatus(clip0, 'rejected');
      else if (k === 'i' && clip0) { const t = ctl.time(); if (t < clip0.end - 1) updateClip({ start: t }); }
      else if (k === 'o' && clip0) { const t = ctl.time(); if (t > clip0.start + 1) updateClip({ end: t }); }
      else if (k === 's') setSafe((v) => { ui.set('safe', !v); return !v; });
      else if (k === 'l') setLoop((v) => { ui.set('loop', !v); return !v; });
    };
    addEventListener('keydown', onKey);
    return () => removeEventListener('keydown', onKey);
  });
  useEffect(() => { ctl.redraw?.(); }, [safe, loop]);

  if (!data || !settings) return html`<div class="page"><div class="skeleton" style="height:420px"></div></div>`;
  if (!clips.length && source.status !== 'ready') return html`<${Processing} source=${source} onRetry=${async () => { await post(`/api/sources/${id}/reprocess`); load(); }} />`;

  if (!clips.length) return html`<div class="page"><div class="panel panel-pad stack" style="max-width:640px;margin:40px auto">
    <h1>${source.title}</h1>
    <p class="muted">Claude didn't find clips worth posting in this video. Try again with a different “what to look for”, more clips, or a wider length range.</p>
    <div class="row"><${FindMore} source=${source} onDone=${load} /><a class="btn ghost" href="#/">Back to library</a></div>
  </div></div>`;

  const approvedCount = clips.filter((c) => c.status === 'approved').length;

  return html`<div class="review">
    <${ClipList} clips=${clips} selId=${clip0?.id} onSelect=${setSelId} filter=${filter} setFilter=${setFilter} onStatus=${setStatus} />
    <section class="stage" aria-label="Preview">
      <div class="stage-top">
        <a class="btn ghost sm" href="#/" aria-label="Back to library">‹ Library</a>
        <div class="grow" style="min-width:0">
          <div class="ellipsis" style="font-weight:600">${source.title}</div>
          <div class="small faint ellipsis">${[source.channel, fmtDur(source.duration), source.prompt ? `looking for “${source.prompt}”` : null].filter(Boolean).join(' · ')}</div>
        </div>
        <select style="width:auto" value=${source.campaign_id || ''} onChange=${(e) => updateSource({ campaign_id: e.target.value })} aria-label="Campaign">
          ${settings.campaigns.map((c) => html`<option value=${c.id}>${c.name}</option>`)}
        </select>
        ${source.status === 'working' || source.status === 'queued' ? html`<span class="pill accent">Finding clips…</span>` : html`<${FindMore} source=${source} onDone=${load} />`}
        <button class="btn primary" onClick=${() => setExporting(true)}>Export approved${approvedCount ? ` (${approvedCount})` : ''}</button>
      </div>
      ${source.warnings?.length ? html`<div class="banner" style="margin:10px 14px 0">${source.warnings.map((w) => html`<p>${w}</p>`)}</div>` : null}
      ${clip ? html`
        <div class="viewer">
          <${Player} source=${source} clip=${clip} rev=${rev} ctl=${ctl} onTime=${setTime} safeZones=${safe} loop=${loop} onState=${setPlaying} />
        </div>
        <div class="transport">
          <button class="btn icon" aria-label=${playing ? 'Pause' : 'Play'} onClick=${() => ctl.toggle()}>${playing ? '❚❚' : '▶'}</button>
          <span class="mono small">${fmtTime(Math.max(0, (time ?? clip.start) - clip.start), true)} <span class="faint">/ ${fmtTime(clip.end - clip.start, true)}</span></span>
          <span class="spacer"></span>
          <label class="toggle small"><input type="checkbox" checked=${loop} onChange=${(e) => { setLoop(e.target.checked); ui.set('loop', e.target.checked); }} />Loop</label>
          <label class="toggle small"><input type="checkbox" checked=${safe} onChange=${(e) => { setSafe(e.target.checked); ui.set('safe', e.target.checked); }} />Safe zones</label>
          <button class=${'btn sm' + (previewJob ? ' loading' : '')} disabled=${!!previewJob} title="Render a quick half-size version through the real export pipeline"
            onClick=${async () => { try { const r = await post(`/api/clips/${clip.id}/preview`); setPreviewJob(r.job_id); } catch (e) { toastError(e); } }}>Exact preview</button>
        </div>
        <${Timeline} clip=${clip} words=${words} loud=${loud} current=${time} duration=${source.duration}
          onSeek=${(t) => ctl.seek(t)}
          onTrim=${(s, e, final) => { if (final) { setDrag(null); updateClip({ start: +s.toFixed(3), end: +e.toFixed(3) }); } else setDrag({ id: clip0.id, start: s, end: e }); }} />
        <div class="trim-readout">
          <span class="faint">Start</span>
          <button class="btn sm ghost icon" title="Start 0.5s earlier" onClick=${() => updateClip({ start: Math.max(0, clip.start - 0.5) })}>−</button>
          <span class="mono">${fmtTime(clip.start, true)}</span>
          <button class="btn sm ghost icon" title="Start 0.5s later" onClick=${() => updateClip({ start: Math.min(clip.end - 1, clip.start + 0.5) })}>+</button>
          <span class="faint" style="margin-left:10px">End</span>
          <button class="btn sm ghost icon" title="End 0.5s earlier" onClick=${() => updateClip({ end: Math.max(clip.start + 1, clip.end - 0.5) })}>−</button>
          <span class="mono">${fmtTime(clip.end, true)}</span>
          <button class="btn sm ghost icon" title="End 0.5s later" onClick=${() => updateClip({ end: Math.min(source.duration, clip.end + 0.5) })}>+</button>
          <span class="mono faint" style="margin-left:10px">${fmtDur(clip.end - clip.start)}</span>
          <span class="spacer"></span>
          ${Math.abs(clip.start - clip.ai_start) > 0.05 || Math.abs(clip.end - clip.ai_end) > 0.05 ? html`<button class="btn sm ghost" onClick=${async () => { const c = await post(`/api/clips/${clip.id}/reset-times`); setData((d) => ({ ...d, clips: d.clips.map((x) => (x.id === c.id ? c : x)) })); setRev((r) => r + 1); }}>Reset to Claude's cut</button>` : null}
        </div>` : html`<div class="empty"><p>No clip selected.</p></div>`}
    </section>
    ${clip ? html`<aside class="col col-right" aria-label="Clip details">
      <div class="inspector-tabs" role="tablist">
        <button role="tab" aria-selected=${tab === 'text'} onClick=${() => setTab('text')}>Text</button>
        <button role="tab" aria-selected=${tab === 'style'} onClick=${() => setTab('style')}>Style</button>
      </div>
      <div class="scroll">
        ${tab === 'text'
          ? html`<${TextTab} source=${source} clip=${clip0} words=${words} time=${time} onClip=${updateClip} reloadWords=${reloadWords} campaign=${campaign} ctl=${ctl} bumpRev=${() => setRev((r) => r + 1)} />`
          : html`<${StyleTab} source=${source} clip=${clip0} clips=${clips} settings=${settings} meta=${meta} campaign=${campaign} onClip=${updateClip} onSource=${updateSource} openCrop=${(l) => { ctl.pause?.(); setCrop(l); }} />`}
      </div>
      <div class="footer-actions">
        <button class=${'btn' + (clip0.status === 'rejected' ? ' danger' : '')} onClick=${() => setStatus(clip0, 'rejected')}>${clip0.status === 'rejected' ? 'Rejected' : 'Reject'} <span class="kbd">X</span></button>
        <button class=${'btn' + (clip0.status === 'approved' ? ' primary' : '')} onClick=${() => setStatus(clip0, 'approved')}>${clip0.status === 'approved' ? '✓ Approved' : 'Approve'} <span class="kbd">A</span></button>
      </div>
    </aside>` : html`<aside class="col col-right"></aside>`}
    ${crop !== undefined ? html`<${CropEditor} source=${source} layout=${crop} time=${time ?? clip?.start} onClose=${() => setCrop(undefined)}
        onSaved=${async (lid) => { await updateSource({ layout_id: lid }); await post('/api/clips/bulk-style', { clip_ids: clips.map((c) => c.id), style: { layout: null } }); load(); }} />` : null}
    ${exporting ? html`<${ExportDialog} source=${source} clips=${clips} campaign=${campaign} settings=${settings} onClose=${() => { setExporting(false); load(); }} />` : null}
    ${previewOpen ? html`<${PreviewDialog} clipId=${previewOpen} onClose=${() => setPreviewOpen(null)} />` : null}
  </div>`;
}

