// Trim timeline: loudness, words, and draggable start/end handles that snap to word edges.
import { html, useEffect, useRef } from './lib.js';

const H = 92;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function pickStep(span) {
  for (const s of [1, 2, 5, 10, 15, 30, 60]) if (span / s <= 12) return s;
  return 120;
}
const label = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;

export function Timeline({ clip, words, loud, current, onTrim, onSeek, duration }) {
  const ref = useRef();
  const view = useRef(null);
  const drag = useRef(null);
  const live = useRef({ start: clip.start, end: clip.end });
  if (!drag.current) live.current = { start: clip.start, end: clip.end };

  // The visible window: the clip plus some context either side (fixed while dragging).
  const computeView = () => {
    const pad = Math.max(6, (clip.end - clip.start) * 0.35);
    view.current = [Math.max(0, clip.start - pad), Math.min(duration || clip.end + pad, clip.end + pad)];
  };
  if (!drag.current && (!view.current || clip.start < view.current[0] || clip.end > view.current[1])) computeView();
  useEffect(() => { if (!drag.current) computeView(); }, [clip.id]);

  const draw = () => {
    const c = ref.current;
    if (!c) return;
    const dpr = devicePixelRatio || 1;
    const w = c.clientWidth;
    if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = H * dpr; }
    const ctx = c.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, H);
    const [v0, v1] = view.current;
    const x = (t) => ((t - v0) / (v1 - v0)) * w;
    const { start, end } = live.current;
    const accent = css('--accent'), ink3 = css('--ink-3'), line = css('--line'), lineStrong = css('--line-strong');

    // ticks
    const step = pickStep(v1 - v0);
    ctx.font = '500 10px "JetBrains Mono", monospace';
    ctx.fillStyle = ink3;
    ctx.strokeStyle = line;
    for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) {
      const xx = Math.round(x(t)) + 0.5;
      ctx.beginPath(); ctx.moveTo(xx, 0); ctx.lineTo(xx, 6); ctx.stroke();
      ctx.fillText(label(t), xx + 3, 10);
    }
    // loudness
    if (loud?.loud?.length) {
      const base = 60;
      loud.loud.forEach((db, i) => {
        const t = loud.start + i * loud.step;
        if (t < v0 - 1 || t > v1) return;
        const hgt = Math.max(1, Math.min(1, (db + base) / base) * 40);
        const inside = t >= start && t <= end;
        ctx.fillStyle = inside ? accent : lineStrong;
        ctx.globalAlpha = inside ? 0.7 : 1;
        ctx.fillRect(x(t), 58 - hgt, Math.max(1, x(t + loud.step) - x(t) - 1), hgt);
        ctx.globalAlpha = 1;
      });
    }
    // words
    for (const wd of words || []) {
      if (wd.e < v0 || wd.s > v1) continue;
      const inside = wd.s >= start - 0.01 && wd.e <= end + 0.01;
      ctx.fillStyle = wd.hidden ? line : inside ? css('--ink-2') : lineStrong;
      ctx.fillRect(x(wd.s), 66, Math.max(2, x(wd.e) - x(wd.s) - 1), 12);
    }
    // dim outside the clip
    ctx.fillStyle = 'rgba(8, 8, 7, 0.62)';
    ctx.fillRect(0, 14, x(start), H - 14);
    ctx.fillRect(x(end), 14, w - x(end), H - 14);
    // region edges + handles
    ctx.fillStyle = accent;
    ctx.fillRect(x(start), 14, x(end) - x(start), 2);
    ctx.fillRect(x(start), H - 2, x(end) - x(start), 2);
    for (const t of [start, end]) {
      const xx = x(t);
      ctx.fillRect(xx - 3, 14, 6, H - 14);
      ctx.fillStyle = css('--on-accent');
      ctx.fillRect(xx - 1, 44, 2, 14);
      ctx.fillStyle = accent;
    }
    // playhead
    if (current != null && current >= v0 && current <= v1) {
      ctx.fillStyle = '#fff';
      ctx.fillRect(Math.round(x(current)) - 1, 0, 2, H);
    }
  };

  useEffect(draw);
  useEffect(() => {
    const ro = new ResizeObserver(draw);
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);

  const tAt = (e) => {
    const r = ref.current.getBoundingClientRect();
    const [v0, v1] = view.current;
    return v0 + ((e.clientX - r.left) / r.width) * (v1 - v0);
  };
  const pxPerSec = () => ref.current.clientWidth / (view.current[1] - view.current[0]);
  const snap = (t, which, free) => {
    if (free || !words?.length) return t;
    let best = null;
    for (const w of words) {
      const edge = which === 'start' ? w.s : w.e;
      const d = Math.abs(edge - t);
      if (d < 0.5 && (!best || d < best.d)) best = { d, edge };
    }
    if (!best) return t;
    return which === 'start' ? Math.max(0, best.edge - 0.08) : best.edge + 0.15;
  };

  const down = (e) => {
    const t = tAt(e);
    const tol = 10 / pxPerSec();
    const { start, end } = live.current;
    ref.current.setPointerCapture(e.pointerId);
    if (Math.abs(t - start) < tol) drag.current = 'start';
    else if (Math.abs(t - end) < tol) drag.current = 'end';
    else { drag.current = 'seek'; onSeek(t); }
  };
  const move = (e) => {
    const t = tAt(e);
    if (!drag.current) {
      const tol = 10 / pxPerSec();
      const near = Math.abs(t - live.current.start) < tol || Math.abs(t - live.current.end) < tol;
      ref.current.style.cursor = near ? 'ew-resize' : 'pointer';
      return;
    }
    if (drag.current === 'seek') { onSeek(Math.max(0, t)); return; }
    const v = snap(t, drag.current, e.altKey);
    if (drag.current === 'start') live.current.start = Math.max(0, Math.min(v, live.current.end - 1));
    else live.current.end = Math.min(duration || Infinity, Math.max(v, live.current.start + 1));
    onTrim(live.current.start, live.current.end, false);
    draw();
  };
  const up = () => {
    const was = drag.current;
    drag.current = null;
    if (was === 'start' || was === 'end') onTrim(live.current.start, live.current.end, true);
  };

  return html`<div class="timeline">
    <canvas ref=${ref} onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${up}
      aria-label="Clip timeline. Drag the handles to trim; hold Option to stop snapping to words."></canvas>
  </div>`;
}
