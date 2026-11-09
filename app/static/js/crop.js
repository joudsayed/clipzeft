// Crop editor: draw the facecam + gameplay boxes once, save them as a layout for a streamer.
import { html, useEffect, useRef, useState, useSettings, saveSettings, toast, toastError, fmtTime } from './lib.js';
import { computeGeometry, drawLayout } from './preview.js';

const OW = 1080, OH = 1920;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const newId = (name) => (name || 'layout').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 24) + '-' + Math.random().toString(36).slice(2, 6);

function panelAspect(which, split) {
  return which === 'facecam' ? OW / (OH * split) : OW / (OH * (1 - split));
}
/** Fix a box's height so it has the panel's aspect in source pixels. */
function lockAspect(b, aspect, sw, sh) {
  let w = b.w, h = (w * sw) / (aspect * sh);
  if (h > 1) { h = 1; w = (h * aspect * sh) / sw; }
  if (w > 1) { w = 1; h = (w * sw) / (aspect * sh); }
  return { x: clamp(b.x, 0, 1 - w), y: clamp(b.y, 0, 1 - h), w, h };
}

function Box({ name, label, box, stageRef, onChange, aspect, sw, sh }) {
  const start = useRef(null);
  const down = (mode) => (e) => {
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    start.current = { mode, px: e.clientX, py: e.clientY, box: { ...box } };
  };
  const move = (e) => {
    const s = start.current;
    if (!s) return;
    const r = stageRef.current.getBoundingClientRect();
    const dx = (e.clientX - s.px) / r.width, dy = (e.clientY - s.py) / r.height;
    let b = { ...s.box };
    if (s.mode === 'move') {
      b.x = clamp(b.x + dx, 0, 1 - b.w); b.y = clamp(b.y + dy, 0, 1 - b.h);
    } else if (s.mode === 'se') {
      b.w = clamp(s.box.w + dx, 0.04, 1 - b.x);
      b = lockAspect(b, aspect, sw, sh);
    } else if (s.mode === 'nw') {
      const right = s.box.x + s.box.w, bottom = s.box.y + s.box.h;
      let w = clamp(s.box.w - dx, 0.04, right);
      let h = (w * sw) / (aspect * sh);
      if (h > bottom) { h = bottom; w = (h * aspect * sh) / sw; }
      b = { x: right - w, y: bottom - h, w, h };
    }
    onChange(b);
  };
  const up = () => { start.current = null; };
  return html`<div class=${'cropbox ' + name} style=${{ left: box.x * 100 + '%', top: box.y * 100 + '%', width: box.w * 100 + '%', height: box.h * 100 + '%' }}
      onPointerDown=${down('move')} onPointerMove=${move} onPointerUp=${up}>
    <span class="tag">${label}</span>
    <i class="handle nw" onPointerDown=${down('nw')} onPointerMove=${move} onPointerUp=${up}></i>
    <i class="handle se" onPointerDown=${down('se')} onPointerMove=${move} onPointerUp=${up}></i>
  </div>`;
}

export function CropEditor({ source, layout, time, onClose, onSaved }) {
  const settings = useSettings();
  const dlg = useRef(), stageRef = useRef(), canvasRef = useRef(), imgRef = useRef();
  const sw = source.width, sh = source.height;
  const known = !!layout && !!settings?.layouts?.some((l) => l.id === layout.id);
  const [draft, setDraft] = useState(() => {
    const base = layout ? JSON.parse(JSON.stringify(layout)) : { kind: 'split', split: 0.4, facecam: { x: 0, y: 0, w: 0.26, h: 0.33 }, gameplay: { x: 0.236, y: 0, w: 0.527, h: 1 } };
    if (base.kind === 'split') {
      base.facecam = lockAspect(base.facecam, panelAspect('facecam', base.split), sw, sh);
      base.gameplay = lockAspect(base.gameplay, panelAspect('gameplay', base.split), sw, sh);
    }
    return base;
  });
  const [name, setName] = useState(layout?.name || (source.channel ? `${source.channel} split` : 'My split'));
  const [frameT, setFrameT] = useState(Math.round(time ?? source.duration / 3));
  const [autoChannel, setAutoChannel] = useState(!!source.channel && (layout?.channels || []).some((c) => c.toLowerCase() === source.channel.toLowerCase()) || (!!source.channel && !known));
  const [busy, setBusy] = useState(false);
  const [imgOk, setImgOk] = useState(false);
  // Changing the layout type always makes a new layout, so built-ins are never overwritten by accident.
  const isNew = !known || draft.kind !== layout.kind;
  useEffect(() => {
    if (draft.kind !== layout?.kind && name === (layout?.name || '')) {
      const label = { split: 'split', center: 'centre crop', blur: 'blurred fit' }[draft.kind];
      setName(source.channel ? `${source.channel} ${label}` : `My ${label}`);
    }
  }, [draft.kind]);

  useEffect(() => { dlg.current.showModal(); }, []);
  const frameUrl = `/api/sources/${source.id}/frame?t=${frameT}`;

  const drawPreview = () => {
    const c = canvasRef.current, im = imgRef.current;
    if (!c || !im || !im.complete || !im.naturalWidth) return;
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#000'; ctx.fillRect(0, 0, c.width, c.height);
    drawLayout(ctx, im, computeGeometry(draft, sw, sh), c.width / OW, 1, im.naturalWidth, im.naturalHeight, sw, sh);
  };
  useEffect(drawPreview);

  const setKind = (kind) => setDraft((d) => {
    const n = { ...d, kind };
    if (kind === 'split') {
      n.split = n.split ?? 0.4;
      n.facecam = lockAspect(n.facecam || { x: 0, y: 0, w: 0.26, h: 0.33 }, panelAspect('facecam', n.split), sw, sh);
      n.gameplay = lockAspect(n.gameplay || { x: 0.236, y: 0, w: 0.527, h: 1 }, panelAspect('gameplay', n.split), sw, sh);
    }
    if (kind === 'center') { n.offset_x = n.offset_x ?? 0.5; n.zoom = n.zoom ?? 1; }
    if (kind === 'blur') { n.fg_zoom = n.fg_zoom ?? 1; n.fg_y = n.fg_y ?? 0.5; }
    return n;
  });
  const setSplit = (split) => setDraft((d) => {
    const keepW = (b, a) => { const c = { ...b }; const cy = c.y + c.h / 2; const r = lockAspect(c, a, sw, sh); r.y = clamp(cy - r.h / 2, 0, 1 - r.h); return r; };
    return { ...d, split, facecam: keepW(d.facecam, panelAspect('facecam', split)), gameplay: keepW(d.gameplay, panelAspect('gameplay', split)) };
  });

  async function save(asNew) {
    if (!name.trim()) return toast('Give the layout a name.', 'error');
    setBusy(true);
    try {
      const id = asNew || isNew ? newId(name) : layout.id;
      const channels = new Set((draft.channels || []).filter(Boolean));
      if (source.channel) autoChannel ? channels.add(source.channel) : channels.delete(source.channel);
      const item = { ...draft, id, name: name.trim(), channels: [...channels] };
      const next = JSON.parse(JSON.stringify(settings));
      const i = next.layouts.findIndex((l) => l.id === id);
      if (i >= 0) next.layouts[i] = item; else next.layouts.push(item);
      if (autoChannel && source.channel) {  // a channel should only auto-pick one layout
        next.layouts.forEach((l) => { if (l.id !== id) l.channels = (l.channels || []).filter((c) => c.toLowerCase() !== source.channel.toLowerCase()); });
      }
      await saveSettings(next);
      toast(`Saved layout "${item.name}"`);
      onSaved(id);
      dlg.current.close();
    } catch (e) { toastError(e); }
    setBusy(false);
  }

  const crop = draft.kind === 'center' ? (() => {
    const g = computeGeometry(draft, sw, sh).parts[0].src;
    return { x: g[0] / sw, y: g[1] / sh, w: g[2] / sw, h: g[3] / sh };
  })() : null;

  return html`<dialog ref=${dlg} onClose=${onClose} style="width:1100px">
    <div class="dialog-head">
      <h2 class="grow">Layout and crop</h2>
      <div class="seg" role="group" aria-label="Layout type">
        <button type="button" aria-pressed=${draft.kind === 'split'} onClick=${() => setKind('split')}>Split</button>
        <button type="button" aria-pressed=${draft.kind === 'center'} onClick=${() => setKind('center')}>Centre crop</button>
        <button type="button" aria-pressed=${draft.kind === 'blur'} onClick=${() => setKind('blur')}>Blurred fit</button>
      </div>
      <button class="btn ghost icon" aria-label="Close" onClick=${() => dlg.current.close()}>✕</button>
    </div>
    <div class="dialog-body">
      <div class="crop-layout">
        <div class="stack">
          <div class="crop-stage" ref=${stageRef}>
            <img ref=${imgRef} src=${frameUrl} alt="Frame from the video" onLoad=${() => { setImgOk(true); drawPreview(); }} />
            ${imgOk && draft.kind === 'split' ? html`
              <${Box} name="gameplay" label="Gameplay (bottom)" box=${draft.gameplay} stageRef=${stageRef} aspect=${panelAspect('gameplay', draft.split)} sw=${sw} sh=${sh}
                onChange=${(b) => setDraft((d) => ({ ...d, gameplay: b }))} />
              <${Box} name="facecam" label="Facecam (top)" box=${draft.facecam} stageRef=${stageRef} aspect=${panelAspect('facecam', draft.split)} sw=${sw} sh=${sh}
                onChange=${(b) => setDraft((d) => ({ ...d, facecam: b }))} />` : null}
            ${imgOk && crop ? html`<div class="cropbox" style=${{ left: crop.x * 100 + '%', top: crop.y * 100 + '%', width: crop.w * 100 + '%', height: crop.h * 100 + '%', cursor: 'default' }}><span class="tag">9:16 frame</span></div>` : null}
          </div>
          <div class="row">
            <span class="small muted" style="width:120px">Frame at <span class="mono">${fmtTime(frameT)}</span></span>
            <input type="range" min="0" max=${Math.floor(source.duration || 0)} step="1" value=${frameT}
              onChange=${(e) => { setImgOk(false); setFrameT(Number(e.target.value)); }} aria-label="Pick a frame to draw on" />
          </div>
          ${draft.kind === 'split' ? html`<p class="help">Drag the boxes over the facecam and the gameplay. Drag a corner to resize; the shape stays locked to the panel so nothing gets squashed.</p>` : null}
        </div>
        <div class="stack">
          <canvas ref=${canvasRef} class="crop-preview" width="270" height="480" aria-label="Result preview"></canvas>
          ${draft.kind === 'split' ? html`<label class="field"><span>Facecam height</span>
            <div class="slider-row"><input type="range" min="0.25" max="0.6" step="0.01" value=${draft.split} onInput=${(e) => setSplit(Number(e.target.value))} /><output>${Math.round(draft.split * 100)}%</output></div></label>` : null}
          ${draft.kind === 'center' ? html`
            <label class="field"><span>Horizontal position</span>
              <div class="slider-row"><input type="range" min="0" max="1" step="0.01" value=${draft.offset_x} onInput=${(e) => setDraft((d) => ({ ...d, offset_x: Number(e.target.value) }))} /><output>${Math.round(draft.offset_x * 100)}%</output></div></label>
            <label class="field"><span>Zoom</span>
              <div class="slider-row"><input type="range" min="1" max="2" step="0.05" value=${draft.zoom} onInput=${(e) => setDraft((d) => ({ ...d, zoom: Number(e.target.value) }))} /><output>${Number(draft.zoom).toFixed(2)}×</output></div></label>` : null}
          ${draft.kind === 'blur' ? html`
            <label class="field"><span>Video zoom</span>
              <div class="slider-row"><input type="range" min="1" max="1.8" step="0.05" value=${draft.fg_zoom} onInput=${(e) => setDraft((d) => ({ ...d, fg_zoom: Number(e.target.value) }))} /><output>${Number(draft.fg_zoom).toFixed(2)}×</output></div></label>
            <label class="field"><span>Vertical position</span>
              <div class="slider-row"><input type="range" min="0.2" max="0.8" step="0.01" value=${draft.fg_y} onInput=${(e) => setDraft((d) => ({ ...d, fg_y: Number(e.target.value) }))} /><output>${Math.round(draft.fg_y * 100)}%</output></div></label>` : null}
          <label class="field"><span>Layout name</span><input type="text" value=${name} onInput=${(e) => setName(e.target.value)} /></label>
          ${source.channel ? html`<label class="check small"><input type="checkbox" checked=${autoChannel} onChange=${(e) => setAutoChannel(e.target.checked)} />
            <span>Use automatically for new videos from <b>${source.channel}</b></span></label>` : null}
        </div>
      </div>
    </div>
    <div class="dialog-foot">
      <span class="help grow">Saved layouts appear in Settings → Layouts.</span>
      <button class="btn ghost" onClick=${() => dlg.current.close()}>Cancel</button>
      ${!isNew ? html`<button class="btn" disabled=${busy} onClick=${() => save(true)}>Save as new layout</button>` : null}
      <button class=${'btn primary' + (busy ? ' loading' : '')} disabled=${busy} onClick=${() => save(false)}>${isNew ? 'Save layout' : `Save "${layout.name}"`}</button>
    </div>
  </dialog>`;
}
