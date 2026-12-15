// Settings: campaigns, caption + heading styles, layouts, defaults, transcription, Claude, export.
import {
  html, useState, useEffect, useMemo, get, post, toast, toastError, useSettings, useMeta, saveSettings, navigate,
  ConfirmButton, loadSettings, fmtAgo, fmtDay, fmtClock, plainHeading,
} from './lib.js';
import { UpdatesSection } from './update.js';

const clone = (o) => JSON.parse(JSON.stringify(o));
const newId = (name) => (name || 'preset').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 20) + '-' + Math.random().toString(36).slice(2, 6);

// ---------------------------------------------------------------- field components
const Text = ({ label, value, onChange, help, placeholder, type = 'text' }) => html`<label class="field"><span>${label}</span>
  <input type=${type} value=${value ?? ''} placeholder=${placeholder} onInput=${(e) => onChange(e.target.value)} />${help ? html`<span class="help">${help}</span>` : null}</label>`;
const Num = ({ label, value, onChange, min, max, step = 1, help }) => html`<label class="field"><span>${label}</span>
  <input type="number" min=${min} max=${max} step=${step} value=${value ?? ''} onInput=${(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))} />${help ? html`<span class="help">${help}</span>` : null}</label>`;
const Sel = ({ label, value, onChange, options, help }) => html`<label class="field"><span>${label}</span>
  <select value=${value ?? ''} onChange=${(e) => onChange(e.target.value)}>${options.map(([v, l]) => html`<option value=${v}>${l}</option>`)}</select>${help ? html`<span class="help">${help}</span>` : null}</label>`;
const Tog = ({ label, value, onChange, help }) => html`<div class="stack tight"><label class="toggle"><input type="checkbox" checked=${!!value} onChange=${(e) => onChange(e.target.checked)} /><span>${label}</span></label>${help ? html`<span class="help">${help}</span>` : null}</div>`;
const Color = ({ label, value, onChange }) => html`<label class="field"><span>${label}</span>
  <div class="row"><input type="color" value=${value || '#ffffff'} onInput=${(e) => onChange(e.target.value.toUpperCase())} /><input type="text" class="mono" value=${value || ''} onChange=${(e) => onChange(e.target.value)} style="width:100px" /></div></label>`;
const Range = ({ label, value, onChange, min, max, step, fmt = (v) => v }) => html`<label class="field"><span>${label}</span>
  <div class="slider-row"><input type="range" min=${min} max=${max} step=${step} value=${value} onInput=${(e) => onChange(Number(e.target.value))} /><output>${fmt(Number(value))}</output></div></label>`;

/** Comma/space separated list that only commits on blur, so typing feels normal. */
function ListInput({ label, value, onChange, help, placeholder, sep = ',' }) {
  const join = (v) => (v || []).join(sep === ',' ? ', ' : ' ');
  const [text, setText] = useState(join(value));
  useEffect(() => setText(join(value)), [JSON.stringify(value)]);
  const commit = () => onChange(text.split(sep === ',' ? ',' : /[\s,]+/).map((s) => s.trim()).filter(Boolean));
  return html`<label class="field"><span>${label}</span>
    <input type="text" value=${text} placeholder=${placeholder} onInput=${(e) => setText(e.target.value)} onBlur=${commit} />${help ? html`<span class="help">${help}</span>` : null}</label>`;
}
function LinesInput({ label, value, onChange, help, rows = 6 }) {
  const [text, setText] = useState((value || []).join('\n'));
  useEffect(() => setText((value || []).join('\n')), [JSON.stringify(value)]);
  return html`<label class="field"><span>${label}</span>
    <textarea rows=${rows} value=${text} onInput=${(e) => setText(e.target.value)} onBlur=${() => onChange(text.split('\n').map((s) => s.trim()).filter(Boolean))}></textarea>${help ? html`<span class="help">${help}</span>` : null}</label>`;
}

function Sample({ kind, style }) {
  const [url, setUrl] = useState(null);
  const key = JSON.stringify(style);
  useEffect(() => {
    const t = setTimeout(async () => {
      try {
        const res = await fetch('/api/style-sample', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ kind, style }) });
        if (!res.ok) return;
        const b = await res.blob();
        setUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(b); });
      } catch { /* preview is best-effort */ }
    }, 250);
    return () => clearTimeout(t);
  }, [key]);
  return url ? html`<img class="sample" src=${url} alt="Preview of this style" />` : html`<div class="sample skeleton"></div>`;
}

/** Picker for a list of presets with New (duplicate) and Delete. */
function PresetBar({ items, sel, setSel, onAdd, onDelete, noun, onNew, newLabel }) {
  return html`<div class="preset-list">
    <div class="seg" role="group" aria-label=${noun}>
      ${items.map((it) => html`<button type="button" aria-pressed=${it.id === sel} onClick=${() => setSel(it.id)}>${it.name || 'Untitled'}</button>`)}
    </div>
    ${onNew ? html`<button class="btn sm primary" onClick=${onNew}>${newLabel}</button>` : null}
    <button class="btn sm" onClick=${onAdd}>Duplicate</button>
    ${items.length > 1 ? html`<${ConfirmButton} class="btn sm ghost danger" confirmText="Delete it?" onConfirm=${onDelete}>Delete<//>` : null}
  </div>`;
}

function usePresets(draft, set, key) {
  const items = draft[key];
  const [sel, setSel] = useState(items[0]?.id);
  const idx = Math.max(0, items.findIndex((x) => x.id === sel));
  const item = items[idx];
  const upd = (k, v) => set([key, idx, k], v);
  const add = () => { const n = { ...clone(item), id: newId(item.name), name: `${item.name} copy` }; set([key], [...items, n]); setSel(n.id); };
  const remove = () => { const rest = items.filter((_, i) => i !== idx); set([key], rest); setSel(rest[0]?.id); };
  return { items, sel: item?.id, setSel, item, upd, add, remove };
}

// ---------------------------------------------------------------- sections
function Campaigns({ draft, set, meta }) {
  const p = usePresets(draft, set, 'campaigns');
  const c = p.item;
  const addNew = () => {
    const n = { ...clone(meta?.campaign_template || {}), id: newId('campaign'), name: 'New campaign' };
    set(['campaigns'], [...draft.campaigns, n]);
    p.setSel(n.id);
  };
  useEffect(() => { if (draft.active_campaign && draft.campaigns.some((x) => x.id === draft.active_campaign)) p.setSel(draft.active_campaign); }, []);
  const opt = (list) => list.map((x) => [x.id, x.name]);
  return html`<div class="stack">
    <p class="muted">Add one campaign for each clipping campaign you join. Picking it switches the required hashtags, the caption and heading look, the export checklist and the rules Claude follows.</p>
    <${PresetBar} items=${p.items} sel=${p.sel} setSel=${p.setSel} onAdd=${p.add} onDelete=${p.remove} noun="Campaigns" onNew=${addNew} newLabel="New campaign" />
    <div class="panel panel-pad stack">
      <${Text} label="Name" value=${c.name} onChange=${(v) => p.upd('name', v)} />
      <${ListInput} label="Required hashtags" sep=" " value=${c.hashtags} onChange=${(v) => p.upd('hashtags', v.map((t) => (t.startsWith('#') ? t : '#' + t)))} placeholder="#BrandClipper"
        help="Always added to the post text of every clip exported for this campaign." />
      <div class="grid3">
        <${Sel} label="Caption style" value=${c.caption_style} onChange=${(v) => p.upd('caption_style', v)} options=${opt(draft.caption_styles)} />
        <${Sel} label="Heading style" value=${c.heading_style} onChange=${(v) => p.upd('heading_style', v)} options=${opt(draft.heading_styles)} />
        <${Sel} label="Default layout" value=${c.layout || ''} onChange=${(v) => p.upd('layout', v)} options=${[['', 'Pick per video'], ...opt(draft.layouts)]} />
      </div>
      <${ListInput} label="Approved creators" value=${c.approved_creators} onChange=${(v) => p.upd('approved_creators', v)} placeholder="Creator names, comma separated"
        help="YouTube videos from other channels get a warning. Leave empty to skip the check." />
      <${ListInput} label="Names to spell right" value=${(c.vocabulary || '').split(',').map((s) => s.trim()).filter(Boolean)} onChange=${(v) => p.upd('vocabulary', v.join(', '))}
        placeholder="Valorant, Jett" help="Helps transcription and fixes capitalisation (e.g. valorant → Valorant)." />
      <label class="field"><span>Rules for Claude's headings and captions</span>
        <textarea rows="3" value=${c.ai_rules} onInput=${(e) => p.upd('ai_rules', e.target.value)}></textarea></label>
      <${Tog} label="Censor swear words in captions (f*ck, sh*t)" value=${c.censor_captions} onChange=${(v) => p.upd('censor_captions', v)}
        help="Brand campaigns often reject clips with uncensored swearing on screen. The audio is left as it is." />
      <${LinesInput} label="Export checklist (one rule per line)" value=${c.checklist} onChange=${(v) => p.upd('checklist', v)} help="Shown when you export. Tick every item before exporting." />
      <${CampaignAutopilot} c=${c} upd=${p.upd} />
      <div class="row">
        ${draft.active_campaign === c.id ? html`<span class="pill accent">Default for new videos</span>` : html`<button class="btn sm" onClick=${() => set(['active_campaign'], c.id)}>Make default for new videos</button>`}
      </div>
    </div>
  </div>`;
}

function CaptionStyles({ draft, set, meta }) {
  const p = usePresets(draft, set, 'caption_styles');
  const s = p.item;
  const fonts = (meta?.fonts || []).map((f) => [f.id, f.label]);
  return html`<div class="stack">
    <${PresetBar} items=${p.items} sel=${p.sel} setSel=${p.setSel} onAdd=${p.add} onDelete=${p.remove} noun="Caption styles" />
    <div class="panel panel-pad stack">
      <${Sample} kind="caption" style=${s} />
      <div class="grid3">
        <${Text} label="Name" value=${s.name} onChange=${(v) => p.upd('name', v)} />
        <${Sel} label="Font" value=${s.font} onChange=${(v) => p.upd('font', v)} options=${fonts} />
        <${Range} label="Size" value=${s.size} min="40" max="160" step="2" onChange=${(v) => p.upd('size', v)} fmt=${(v) => v + 'px'} />
      </div>
      <div class="grid4">
        <${Color} label="Text" value=${s.color} onChange=${(v) => p.upd('color', v)} />
        <${Color} label="Current word" value=${s.active_color} onChange=${(v) => p.upd('active_color', v)} />
        <${Color} label="Outline" value=${s.stroke_color} onChange=${(v) => p.upd('stroke_color', v)} />
        <${Range} label="Outline width" value=${s.stroke_width} min="0" max="18" step="1" onChange=${(v) => p.upd('stroke_width', v)} fmt=${(v) => v + 'px'} />
      </div>
      <div class="grid3">
        <${Sel} label="Highlight the current word with" value=${s.highlight} onChange=${(v) => p.upd('highlight', v)} options=${[['color', 'Colour'], ['box', 'Box behind it'], ['none', 'Nothing']]} />
        ${s.highlight === 'box' ? html`<${Color} label="Box" value=${s.box_color} onChange=${(v) => p.upd('box_color', v)} />
          <${Color} label="Text on box" value=${s.box_text_color} onChange=${(v) => p.upd('box_text_color', v)} />` : null}
      </div>
      <div class="grid4">
        <${Sel} label="Words at a time" value=${String(s.max_words)} onChange=${(v) => p.upd('max_words', Number(v))} options=${[1, 2, 3, 4, 5, 6].map((n) => [String(n), String(n)])} />
        <${Sel} label="Lines" value=${String(s.max_lines)} onChange=${(v) => p.upd('max_lines', Number(v))} options=${[['1', '1'], ['2', '2'], ['3', '3']]} />
        <${Range} label="Height on screen" value=${s.position} min="0.3" max="0.85" step="0.01" onChange=${(v) => p.upd('position', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
        <${Sel} label="Animation" value=${s.animation} onChange=${(v) => p.upd('animation', v)} options=${[['pop', 'Pop in'], ['none', 'None']]} />
      </div>
      <div class="row wrap" style="gap:24px">
        <${Tog} label="UPPERCASE" value=${s.uppercase} onChange=${(v) => p.upd('uppercase', v)} />
        <${Tog} label="Remove punctuation" value=${s.strip_punctuation} onChange=${(v) => p.upd('strip_punctuation', v)} />
        <${Tog} label="Drop shadow" value=${s.shadow} onChange=${(v) => p.upd('shadow', v)} />
        <${Tog} label="Show emoji pops" value=${s.emoji} onChange=${(v) => p.upd('emoji', v)} />
      </div>
      <p class="help">Keep captions between about 30% and 75% height so TikTok's and Reels' buttons don't cover them. Turn on Safe zones in the review screen to check.</p>
    </div>
  </div>`;
}

function HeadingStyles({ draft, set, meta }) {
  const p = usePresets(draft, set, 'heading_styles');
  const s = p.item;
  const fonts = (meta?.fonts || []).map((f) => [f.id, f.label]);
  return html`<div class="stack">
    <${PresetBar} items=${p.items} sel=${p.sel} setSel=${p.setSel} onAdd=${p.add} onDelete=${p.remove} noun="Heading styles" />
    <div class="panel panel-pad stack">
      <${Sample} kind="heading" style=${s} />
      <div class="grid3">
        <${Text} label="Name" value=${s.name} onChange=${(v) => p.upd('name', v)} />
        <${Sel} label="Font" value=${s.font} onChange=${(v) => p.upd('font', v)} options=${fonts} />
        <${Range} label="Size" value=${s.size} min="36" max="100" step="2" onChange=${(v) => p.upd('size', v)} fmt=${(v) => v + 'px'} />
      </div>
      <div class="grid4">
        <${Color} label="Text" value=${s.color} onChange=${(v) => p.upd('color', v)} />
        <${Color} label="*Highlighted* words" value=${s.accent_color} onChange=${(v) => p.upd('accent_color', v)} />
        <${Color} label="Outline" value=${s.stroke_color} onChange=${(v) => p.upd('stroke_color', v)} />
        <${Range} label="Outline width" value=${s.stroke_width} min="0" max="18" step="1" onChange=${(v) => p.upd('stroke_width', v)} fmt=${(v) => v + 'px'} />
      </div>
      <div class="grid4">
        <${Tog} label="Box behind text" value=${s.box} onChange=${(v) => p.upd('box', v)} />
        ${s.box ? html`<${Color} label="Box" value=${s.box_color} onChange=${(v) => p.upd('box_color', v)} />
          <${Range} label="Box opacity" value=${s.box_opacity} min="0.3" max="1" step="0.02" onChange=${(v) => p.upd('box_opacity', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
          <${Range} label="Corner radius" value=${s.radius} min="0" max="40" step="1" onChange=${(v) => p.upd('radius', v)} fmt=${(v) => v + 'px'} />` : null}
      </div>
      <div class="grid4">
        <${Range} label="Height on screen" value=${s.position} min="0.05" max="0.5" step="0.01" onChange=${(v) => p.upd('position', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
        <${Range} label="Max width" value=${s.max_width} min="0.5" max="0.95" step="0.01" onChange=${(v) => p.upd('max_width', v)} fmt=${(v) => Math.round(v * 100) + '%'} />
        <${Range} label="Tilt" value=${s.rotate} min="-6" max="6" step="0.5" onChange=${(v) => p.upd('rotate', v)} fmt=${(v) => v + '°'} />
        <${Sel} label="Show" value=${String(s.duration || 0)} onChange=${(v) => p.upd('duration', Number(v))} options=${[['0', 'Whole clip'], ['3', 'First 3 s'], ['5', 'First 5 s'], ['8', 'First 8 s']]} />
      </div>
      <${Tog} label="UPPERCASE" value=${s.uppercase} onChange=${(v) => p.upd('uppercase', v)} />
    </div>
  </div>`;
}

function Layouts({ draft, set }) {
  return html`<div class="stack">
    <p class="muted">Draw crop boxes on a video's review screen (Style → Edit crop). Here you can rename layouts, pick which channels use them automatically, or delete them.</p>
    <div class="panel">
      ${draft.layouts.map((l, i) => html`<div class="jobrow" style="grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto" key=${l.id}>
        <${Text} label=${`Name (${l.kind === 'split' ? 'split' : l.kind === 'blur' ? 'blurred fit' : 'centre crop'})`} value=${l.name} onChange=${(v) => set(['layouts', i, 'name'], v)} />
        <${ListInput} label="Use automatically for channels" value=${l.channels} onChange=${(v) => set(['layouts', i, 'channels'], v)} placeholder="Channel name" />
        ${draft.layouts.length > 1 ? html`<${ConfirmButton} class="btn sm ghost danger" confirmText="Delete?" onConfirm=${() => set(['layouts'], draft.layouts.filter((_, k) => k !== i))}>Delete<//>` : html`<span></span>`}
      </div>`)}
    </div>
  </div>`;
}

function Defaults({ draft, set, meta }) {
  const cd = draft.clip_defaults, ed = draft.edit_defaults;
  return html`<div class="stack">
    <div class="panel panel-pad stack">
      <h3>New videos</h3>
      <div class="grid3">
        <${Num} label="Clips to find" value=${cd.count} min="1" max="30" onChange=${(v) => set(['clip_defaults', 'count'], v)} />
        <${Num} label="Shortest clip (s)" value=${cd.min_len} min="5" max="180" onChange=${(v) => set(['clip_defaults', 'min_len'], v)} />
        <${Num} label="Longest clip (s)" value=${cd.max_len} min="5" max="180" onChange=${(v) => set(['clip_defaults', 'max_len'], v)} />
      </div>
      <${Tog} label="Use YouTube live chat replay when available" value=${cd.use_chat} onChange=${(v) => set(['clip_defaults', 'use_chat'], v)} />
    </div>
    <div class="panel panel-pad stack">
      <h3>Edits (each clip can change these)</h3>
      <${Tog} label="Cut dead air by default" value=${ed.trim_silence} onChange=${(v) => set(['edit_defaults', 'trim_silence'], v)} />
      <${Range} label="Cut pauses longer than" value=${ed.silence_gap} min="0.4" max="2" step="0.1" onChange=${(v) => set(['edit_defaults', 'silence_gap'], v)} fmt=${(v) => v.toFixed(1) + 's'} />
      <${Tog} label="Find the facecam in new videos" value=${draft.auto_facecam !== false} onChange=${(v) => set(['auto_facecam'], v)}
        help="When a streamer's facecam is found, new videos use a split layout: facecam on top, gameplay below. Videos with a saved layout for their channel keep it." />
      <${Tog} label="Punch-in zoom on big reactions by default" value=${ed.auto_zoom} onChange=${(v) => set(['edit_defaults', 'auto_zoom'], v)} />
      <${Sel} label="Default sound on emoji pops" value=${ed.emoji_sfx || ''} onChange=${(v) => set(['edit_defaults', 'emoji_sfx'], v)}
        options=${[['', 'No sound'], ...(meta?.sfx || []).map((f) => [f, f])]} help="Put your own .mp3/.wav sound effects in the SFX folder." />
      <div><button class="btn sm" onClick=${() => post('/api/open-folder', { which: 'sfx' })}>Open SFX folder</button></div>
    </div>
  </div>`;
}

function Transcription({ draft, set, meta }) {
  const t = draft.transcription;
  return html`<div class="panel panel-pad stack">
    <${Sel} label="Whisper model" value=${t.model} onChange=${(v) => set(['transcription', 'model'], v)}
      options=${(meta?.whisper_models || []).map((m) => [m.id, m.label])}
      help=${`This Mac has ${meta?.ram_gb ?? '?'} GB of memory. Changing the model re-transcribes videos you process from now on.`} />
    <${Sel} label="Language" value=${t.language} onChange=${(v) => set(['transcription', 'language'], v)}
      options=${[['en', 'English'], ['auto', 'Detect automatically'], ['es', 'Spanish'], ['pt', 'Portuguese'], ['fr', 'French'], ['de', 'German'], ['ja', 'Japanese'], ['ko', 'Korean']]} />
    <p class="help">The model downloads once (on your first video, or from the Health page).</p>
  </div>`;
}

function CampaignAutopilot({ c, upd }) {
  const ap = { enabled: false, per_day: 2, min_score: 75, instagram: false, tiktok: false, ...(c.autopilot || {}) };
  const setAp = (k, v) => upd('autopilot', { ...ap, [k]: v });
  return html`<div class="stack" style="border-top:1px solid var(--line);padding-top:12px">
    <h3>Autopilot for this campaign</h3>
    <${LinesInput} label="Creator channels to watch (one link per line)" rows="3" value=${c.creator_channels} onChange=${(v) => upd('creator_channels', v)}
      help="YouTube or Twitch channel links. New streams and videos are added to your library and clipped. The first check only takes each channel's newest video." />
    <${Tog} label="Clip and export this campaign's new videos automatically" value=${ap.enabled} onChange=${(v) => setAp('enabled', v)}
      help="Turning this on means you're happy for clips to be exported without you ticking the checklist above each time. Autopilot only picks clips at or above the score below." />
    ${ap.enabled ? html`<div class="grid2">
      <${Num} label="Clips to post per day" min="1" max="10" value=${ap.per_day} onChange=${(v) => setAp('per_day', v || 1)} />
      <${Num} label="Lowest score to use" min="40" max="100" value=${ap.min_score} onChange=${(v) => setAp('min_score', v || 75)} />
    </div>
    <${Tog} label="Publish to Instagram as Reels by itself" value=${ap.instagram} onChange=${(v) => setAp('instagram', v)}
      help="Posts publicly at each slot with the post text and hashtags. You still submit the link to the campaign within 30 minutes; you'll get a notification." />
    <${Tog} label="Send to my TikTok inbox as drafts" value=${ap.tiktok} onChange=${(v) => setAp('tiktok', v)}
      help="TikTok only lets audited apps post publicly, so the clip waits in your TikTok inbox. Open it, paste the caption and post." />` : null}
  </div>`;
}

function AutopilotSettings({ draft, set }) {
  const ap = draft.autopilot || {};
  const ig = draft.instagram || {};
  const tt = draft.tiktok || {};
  const [st, setSt] = useState(null);
  const [igToken, setIgToken] = useState('');
  const [busy, setBusy] = useState('');
  const refresh = () => get('/api/autopilot').then(setSt).catch(toastError);
  useEffect(() => { refresh(); const t = setInterval(refresh, 15000); return () => clearInterval(t); }, []);
  const camps = Object.fromEntries(draft.campaigns.map((c) => [c.id, c.name]));
  async function run(key, fn) { setBusy(key); try { await fn(); } catch (e) { toastError(e); } setBusy(''); }
  const testIg = () => run('ig', async () => {
    const r = await post('/api/autopilot/instagram', { token: igToken.trim(), login: ig.login || 'instagram' });
    setIgToken(''); await loadSettings(true); refresh(); toast(`Instagram connected as @${r.username}`);
  });
  const connectTt = () => run('tt', async () => {
    const r = await get('/api/autopilot/tiktok/connect');
    window.open(r.url, '_blank', 'noopener');
    toast('Sign in to TikTok in the new tab, then come back here.');
  });
  const checkNow = () => run('check', async () => { await post('/api/autopilot/check'); toast('Checking channels…'); setTimeout(refresh, 4000); });
  const skip = (id) => run('skip', async () => { await post(`/api/exports/${id}/autopilot-skip`); refresh(); });
  const routeText = (r) => ({ waiting: 'waiting', working: 'posting…', posted: 'posted', draft: 'draft in inbox', error: 'failed', skipped: 'skipped' }[r.status] || r.status);
  const routeTone = (r) => ({ posted: 'accent', draft: 'second', error: 'danger', working: 'warn' }[r.status] || '');
  return html`<div class="stack">
    <p class="muted">Autopilot watches your campaigns' creator channels, clips new videos, picks the best clips and posts them at your slot times. Set which campaigns it runs for in Campaigns.</p>
    <div class="panel panel-pad stack">
      <${Tog} label="Autopilot on" value=${ap.enabled} onChange=${(v) => set(['autopilot', 'enabled'], v)}
        help="Clipzeft has to be open on your Mac for this to work. If the Mac is asleep at a slot, the clip moves to the next free slot." />
      <${ListInput} label="Posting slots (24-hour, this Mac's time)" value=${ap.slots} onChange=${(v) => set(['autopilot', 'slots'], v)} placeholder="13:00, 18:00, 21:30"
        help="At most one clip per slot. Each post lands a few minutes either side so it doesn't look scheduled." />
      <div class="grid2">
        <${Num} label="Shift each post by up to (minutes)" min="0" max="30" value=${ap.jitter_min} onChange=${(v) => set(['autopilot', 'jitter_min'], v)} />
        <${Num} label="Check channels every (minutes)" min="15" max="720" value=${ap.check_every_min} onChange=${(v) => set(['autopilot', 'check_every_min'], v)} />
        <${Num} label="Most clips to use from one video" min="1" max="8" value=${ap.max_per_video} onChange=${(v) => set(['autopilot', 'max_per_video'], v)} />
      </div>
    </div>

    <div class="panel panel-pad stack">
      <h3>Instagram</h3>
      <p class="help">Needs an Instagram professional (business or creator) account and a token from your Meta app with the instagram_business_content_publish permission. Instagram Login tokens post through a temporary one-file link, which needs <code class="cmd">brew install cloudflared</code>. See docs/AUTOPILOT.md for the steps.</p>
      <div class="row">${st?.instagram?.connected ? html`<span class="pill accent">Connected as @${st.instagram.username}</span>` : html`<span class="pill">Not connected</span>`}</div>
      <div class="grid2">
        <${Sel} label="Token type" value=${ig.login || 'instagram'} onChange=${(v) => set(['instagram', 'login'], v)}
          options=${[['instagram', 'Instagram Login (recommended)'], ['facebook', 'Facebook Login (uploads directly)']]} />
        <label class="field"><span>Access token</span>
          <input type="password" value=${igToken} placeholder=${ig.token_set ? 'Saved' : 'Paste your long-lived token'} onInput=${(e) => setIgToken(e.target.value)} /></label>
      </div>
      <div class="row">
        <button class=${'btn sm' + (busy === 'ig' ? ' loading' : '')} disabled=${!igToken.trim() && !ig.token_set} onClick=${testIg}>${igToken.trim() ? 'Save and test' : 'Test connection'}</button>
        ${st?.instagram?.connected ? html`<button class="btn sm ghost danger" onClick=${() => run('igoff', async () => { await post('/api/autopilot/instagram/disconnect'); await loadSettings(true); refresh(); })}>Disconnect</button>` : null}
      </div>
    </div>

    <div class="panel panel-pad stack">
      <h3>TikTok (drafts in your inbox)</h3>
      <p class="help">Create an app at TikTok for Developers with Login Kit (Desktop) and Content Posting API, add the scope video.upload, and register this redirect address: <code class="cmd">${st?.tiktok?.redirect_uri || ''}</code>. Save the key and secret below, then connect.</p>
      <div class="row">${st?.tiktok?.connected ? html`<span class="pill accent">Connected</span>` : html`<span class="pill">Not connected</span>`}</div>
      <div class="grid2">
        <${Text} label="Client key" value=${tt.client_key} onChange=${(v) => set(['tiktok', 'client_key'], v)} />
        <${Text} type="password" label="Client secret" value=${tt.client_secret} onChange=${(v) => set(['tiktok', 'client_secret'], v)} placeholder=${tt.client_secret_set ? 'Saved' : ''} />
      </div>
      <div class="row">
        <button class=${'btn sm' + (busy === 'tt' ? ' loading' : '')} disabled=${!st?.tiktok?.app_set} onClick=${connectTt} title=${st?.tiktok?.app_set ? '' : 'Save the client key and secret first'}>Connect TikTok</button>
        ${st?.tiktok?.connected ? html`<button class="btn sm ghost danger" onClick=${() => run('ttoff', async () => { await post('/api/autopilot/tiktok/disconnect'); refresh(); })}>Disconnect</button>` : null}
      </div>
    </div>

    <div class="panel panel-pad stack">
      <div class="row"><h3 class="grow">What Autopilot is doing</h3>
        <button class=${'btn sm' + (busy === 'check' || st?.checking ? ' loading' : '')} disabled=${!st?.enabled} onClick=${checkNow}>Check channels now</button></div>
      <p class="help">${st?.last_check ? `Last checked ${fmtAgo(st.last_check)}.` : 'Not checked yet.'} ${st?.last_error ? html`<span style="color:var(--danger)">${st.last_error}</span>` : ''}</p>
      ${(st?.exports || []).length ? html`<div class="stack tight">${st.exports.map((x) => html`<div class="row small">
        <span class="grow">${x.scheduled_at ? `${fmtDay(x.scheduled_at)} ${fmtClock(x.scheduled_at)}` : ''} · ${plainHeading(x.heading) || 'Clip'} <span class="faint">(${camps[x.campaign_id] || ''})</span></span>
        ${Object.entries(x.autopost || {}).map(([p, r]) => html`<span class=${'pill ' + routeTone(r)} title=${r.error || r.url || ''}>${p === 'instagram' ? 'Instagram' : 'TikTok'}: ${routeText(r)}</span>`)}
        ${Object.values(x.autopost || {}).some((r) => ['waiting', 'error'].includes(r.status)) ? html`<button class="btn sm ghost" onClick=${() => skip(x.id)}>Don't post</button>` : null}
      </div>`)}</div>` : html`<p class="small faint">No clips from Autopilot yet.</p>`}
    </div>
  </div>`;
}

function Claude({ draft, set }) {
  const a = draft.ai;
  return html`<div class="stack">
    <div class="panel panel-pad stack">
      <h3>Claude Code (your Claude plan)</h3>
      <div class="grid2">
        <${Sel} label="Model" value=${a.claude_model} onChange=${(v) => set(['ai', 'claude_model'], v)}
          options=${[['sonnet', 'Sonnet (recommended)'], ['opus', 'Opus (best picks, uses more of your plan)'], ['haiku', 'Haiku (fastest, lightest)']]} />
        <${Sel} label="Thinking effort" value=${a.claude_effort || 'medium'} onChange=${(v) => set(['ai', 'claude_effort'], v)}
          options=${[['low', 'Low (fastest)'], ['medium', 'Medium (recommended)'], ['high', 'High (slower, more careful)']]} />
      </div>
      <${Tog} label="Compare all candidates before keeping the best" value=${a.rerank !== false} onChange=${(v) => set(['ai', 'rerank'], v)}
        help="One extra Claude call per video. It ranks every candidate side by side, so clips from different parts of a long stream are judged on the same scale, and it can move a start onto a stronger hook." />
      <p class="help">Runs <code class="cmd">claude -p</code> with your logged-in plan, with no tools and none of your personal Claude Code settings.</p>
    </div>
    <div class="panel panel-pad stack">
      <h3>API key fallback (optional)</h3>
      <p class="help">Only used when Claude Code isn't logged in or you've hit your plan's limit. Billed per token by Anthropic.</p>
      <${Tog} label="Use the API key when Claude Code can't" value=${a.api_fallback} onChange=${(v) => set(['ai', 'api_fallback'], v)} />
      <div class="grid2">
        <${Text} type="password" label="Anthropic API key" value=${a.api_key} onChange=${(v) => set(['ai', 'api_key'], v)}
          placeholder=${a.api_key_set ? `Saved (${a.api_key_hint})` : 'sk-ant-…'} help="Stored only in settings.json on this Mac, which git ignores." />
        <${Sel} label="API model" value=${a.api_model} onChange=${(v) => set(['ai', 'api_model'], v)}
          options=${[['claude-opus-5-5', 'Claude Opus 5.5'], ['claude-sonnet-5-5', 'Claude Sonnet 5.5'], ['claude-haiku-5-5', 'Claude Haiku 5.5']]} />
      </div>
      ${a.api_key_set ? html`<div><button class="btn sm ghost danger" onClick=${() => { set(['ai', 'clear_api_key'], true); set(['ai', 'api_key_set'], false); }}>Remove saved key</button></div>` : null}
    </div>
  </div>`;
}

function ExportSettings({ draft, set }) {
  const x = draft.export;
  async function choose() {
    try { const r = await post('/api/pick-folder'); if (r.path) set(['export_dir'], r.path); } catch (e) { toastError(e); }
  }
  return html`<div class="stack">
    <div class="panel panel-pad stack">
      <div class="row" style="align-items:flex-end">
        <div class="grow"><${Text} label="Export folder" value=${draft.export_dir} onChange=${(v) => set(['export_dir'], v)} /></div>
        <button class="btn" onClick=${choose}>Choose…</button>
      </div>
      <div class="grid2">
        <${Sel} label="Frame rate" value=${x.fps} onChange=${(v) => set(['export', 'fps'], v)} options=${[['source', 'Match the video (up to 60 fps)'], ['30', 'Always 30 fps']]} />
        <${Sel} label="Quality" value=${x.quality} onChange=${(v) => set(['export', 'quality'], v)} options=${[['high', 'High (about 14 Mbps at 60 fps)'], ['smaller', 'Smaller files']]} />
      </div>
      <${Tog} label="Require the campaign checklist before exporting" value=${x.require_checklist} onChange=${(v) => set(['export', 'require_checklist'], v)} />
    </div>
    <div class="panel panel-pad stack">
      <${Text} label="Library folder" value=${draft.library_dir} onChange=${(v) => set(['library_dir'], v)} help="Where downloads, transcripts and the database live. Restart the app after changing it." />
    </div>
  </div>`;
}

function Platforms({ draft, set }) {
  return html`<div class="panel panel-pad stack">
    <${LinesInput} label="Platforms you post to (one per line)" rows="4" value=${draft.platforms} onChange=${(v) => v.length && set(['platforms'], v)}
      help="Shown when you mark a clip as posted." />
  </div>`;
}

const SECTIONS = [
  ['campaigns', 'Campaigns', Campaigns], ['captions', 'Caption styles', CaptionStyles], ['headings', 'Heading styles', HeadingStyles],
  ['layouts', 'Layouts', Layouts], ['defaults', 'Clip defaults', Defaults], ['transcription', 'Transcription', Transcription],
  ['autopilot', 'Autopilot', AutopilotSettings],
  ['claude', 'Claude', Claude], ['export', 'Export & folders', ExportSettings], ['platforms', 'Platforms', Platforms],
  ['updates', 'Updates', (p) => html`<${UpdatesSection} ...${p} Tog=${Tog} />`],
];

export function SettingsPage({ section }) {
  const saved = useSettings();
  const meta = useMeta();
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (saved && !draft) setDraft(clone(saved)); }, [saved]);
  const dirty = useMemo(() => draft && saved && JSON.stringify(draft) !== JSON.stringify(saved), [draft, saved]);
  useEffect(() => {
    const warn = (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } };
    addEventListener('beforeunload', warn);
    return () => removeEventListener('beforeunload', warn);
  }, [dirty]);
  if (!draft) return html`<div class="page"><div class="skeleton" style="height:400px"></div></div>`;
  const set = (path, value) => setDraft((d) => {
    const n = clone(d);
    let o = n;
    for (const k of path.slice(0, -1)) o = o[k];
    o[path[path.length - 1]] = value;
    return n;
  });
  async function save() {
    setBusy(true);
    try { const s = await saveSettings(draft); setDraft(clone(s)); toast('Settings saved'); } catch (e) { toastError(e); }
    setBusy(false);
  }
  const cur = SECTIONS.find(([k]) => k === section) || SECTIONS[0];
  const Section = cur[2];
  return html`<div class="page">
    <div class="page-head"><h1 class="grow">Settings</h1></div>
    <div class="settings">
      <nav class="settings-nav" aria-label="Settings sections">
        ${SECTIONS.map(([k, l]) => html`<button aria-current=${k === cur[0] ? 'true' : null} onClick=${() => navigate('#/settings/' + k, true)}>${l}</button>`)}
      </nav>
      <div>
        <h2 style="margin-bottom:12px">${cur[1]}</h2>
        <${Section} draft=${draft} set=${set} meta=${meta} />
        <div class="savebar">
          <button class=${'btn primary' + (busy ? ' loading' : '')} disabled=${!dirty || busy} onClick=${save}>Save settings</button>
          ${dirty ? html`<button class="btn ghost" onClick=${() => setDraft(clone(saved))}>Discard changes</button><span class="small muted">Unsaved changes</span>` : html`<span class="small faint">All changes saved</span>`}
        </div>
      </div>
    </div>
  </div>`;
}
