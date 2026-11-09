// Live 9:16 preview: draws the source video into the chosen layout on a canvas and
// lays the server-rendered caption/heading images on top (the same images the export uses).
import { html, useEffect, useRef, useState, get, toastError } from './lib.js';

const OW = 1080, OH = 1920;
export const PREVIEW_W = 540, PREVIEW_H = 960;

// ---- geometry (mirrors render.py: fit_aspect / panels) ----
export function fitAspect(x, y, w, h, aspect) {
  if (w / h > aspect) { const nw = h * aspect; return [x + (w - nw) / 2, y, nw, h]; }
  const nh = w / aspect; return [x, y + (h - nh) / 2, w, nh];
}
const even = (v) => Math.floor(v / 2) * 2;
export function computeGeometry(layout, sw, sh) {
  const kind = layout?.kind || 'center';
  if (kind === 'split') {
    const top = even(OH * Number(layout.split ?? 0.4));
    const parts = [['facecam', [0, 0, OW, top]], ['gameplay', [0, top, OW, OH - top]]].map(([name, dst]) => {
      const b = layout[name] || { x: 0, y: 0, w: 1, h: 1 };
      const src = fitAspect(b.x * sw, b.y * sh, Math.max(16, b.w * sw), Math.max(16, b.h * sh), dst[2] / dst[3]);
      return { name, src, dst };
    });
    return { kind, parts };
  }
  if (kind === 'blur') {
    const zoom = Math.max(1, Number(layout.fg_zoom ?? 1));
    const fw = sw / zoom, fx = (sw - fw) / 2;
    const fgH = even(OW * sh / fw);
    const fgY = Math.floor(Number(layout.fg_y ?? 0.5) * OH - fgH / 2);
    return { kind, bg: fitAspect(0, 0, sw, sh, OW / OH), fg: { src: [fx, 0, fw, sh], dst: [0, fgY, OW, fgH] } };
  }
  const zoom = Math.max(1, Number(layout?.zoom ?? 1));
  let h = sh / zoom, w = h * OW / OH;
  if (w > sw) { w = sw; h = w * OH / OW; }
  const cx = Number(layout?.offset_x ?? 0.5) * sw;
  const x = Math.min(Math.max(0, cx - w / 2), sw - w);
  return { kind: 'center', parts: [{ name: 'frame', src: [x, (sh - h) / 2, w, h], dst: [0, 0, OW, OH] }] };
}

function zoomRect([x, y, w, h], z) {
  if (z === 1) return [x, y, w, h];
  const nw = w / z, nh = h / z;
  return [x + (w - nw) / 2, y + (h - nh) / 2, nw, nh];
}

/** Draw a layout. media: video or image; (mw, mh) its pixel size; (sw, sh) the size geometry was computed for. */
export function drawLayout(ctx, media, geo, scale, zoom, mw, mh, sw, sh) {
  const kx = mw / sw, ky = mh / sh;
  const src = ([x, y, w, h]) => [x * kx, y * ky, w * kx, h * ky];
  const dst = ([x, y, w, h]) => [x * scale, y * scale, w * scale, h * scale];
  if (geo.kind === 'blur') {
    ctx.save();
    ctx.filter = `blur(${Math.round(40 * scale)}px) brightness(0.88) saturate(1.1)`;
    const [bx, by, bw, bh] = src(geo.bg);
    ctx.drawImage(media, bx, by, bw, bh, -20 * scale, -20 * scale, (OW + 40) * scale, (OH + 40) * scale);
    ctx.restore();
    ctx.drawImage(media, ...src(zoomRect(geo.fg.src, zoom)), ...dst(geo.fg.dst));
    return;
  }
  for (const p of geo.parts) {
    const z = (p.name === 'facecam' || p.name === 'frame') ? zoom : 1;
    ctx.drawImage(media, ...src(zoomRect(p.src, z)), ...dst(p.dst));
  }
}

export function zoomAt(t, zooms, amount, timing) {
  if (!zooms?.length) return 1;
  const [rise, hold, fall] = timing;
  let env = 0;
  for (const t0 of zooms) {
    const up = Math.min(1, Math.max(0, (t - t0) / rise));
    const down = Math.min(1, Math.max(0, (t0 + rise + hold + fall - t) / fall));
    const e = Math.min(up, down);
    env = Math.max(env, e * e * (3 - 2 * e));
  }
  return 1 + amount * env;
}

export function toOutput(t, pieces) {
  let acc = 0;
  for (const [a, b] of pieces) {
    if (t < a) return null;
    if (t <= b) return acc + (t - a);
    acc += b - a;
  }
  return null;
}

export function drawSafeZones(ctx, scale) {
  const zones = [[0, 0, OW, 170, 'Top bar'], [930, 760, 150, 800, 'Buttons'], [0, 1530, OW, 390, 'Caption & username']];
  ctx.save();
  for (const [x, y, w, h, label] of zones) {
    ctx.fillStyle = 'rgba(255, 70, 90, 0.22)';
    ctx.fillRect(x * scale, y * scale, w * scale, h * scale);
    ctx.strokeStyle = 'rgba(255, 120, 130, 0.9)';
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(x * scale + 0.5, y * scale + 0.5, w * scale - 1, h * scale - 1);
    ctx.fillStyle = 'rgba(255,255,255,0.9)';
    ctx.font = `600 ${Math.round(22 * scale)}px "Instrument Sans", sans-serif`;
    ctx.fillText(label, x * scale + 8, y * scale + 26 * scale + 4);
  }
  ctx.restore();
}

const imgCache = new Map();
function loadImg(url) {
  if (imgCache.has(url)) return imgCache.get(url);
  const p = new Promise((res) => {
    const im = new Image();
    im.onload = () => res(im);
    im.onerror = () => res(null);
    im.src = url;
  });
  imgCache.set(url, p);
  if (imgCache.size > 1500) imgCache.delete(imgCache.keys().next().value);
  return p;
}

function findOverlay(list, t) {
  let lo = 0, hi = list.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const o = list[mid];
    if (t < o.t0) hi = mid - 1;
    else if (t >= o.t1) lo = mid + 1;
    else return o;
  }
  return null;
}

/**
 * ctl: an object the parent keeps; Player fills in play/pause/toggle/seek/time.
 * onTime(sourceSeconds): called ~10x a second while playing or after seeks.
 */
export function Player({ source, clip, rev, ctl, onTime, safeZones, loop, onState }) {
  const videoRef = useRef(), canvasRef = useRef();
  const mRef = useRef(null);
  const imgs = useRef(new Map());
  const dirty = useRef(true);
  const clipRef = useRef(clip);
  const loopRef = useRef(loop);
  const safeRef = useRef(safeZones);
  const lastTimeCb = useRef(0);
  const [ready, setReady] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [videoErr, setVideoErr] = useState(null);
  clipRef.current = clip; loopRef.current = loop; safeRef.current = safeZones;
  useEffect(() => { dirty.current = true; }, [safeZones, loop]);

  const pieces = () => mRef.current?.pieces || [[clipRef.current.start, clipRef.current.end]];

  // Overlay manifest for this clip (re-fetched whenever the clip is edited).
  useEffect(() => {
    let alive = true;
    setRefreshing(true);
    const t = setTimeout(async () => {
      try {
        const m = await get(`/api/clips/${clip.id}/overlays`);
        const files = [...m.captions.map((c) => c.file), m.heading?.file].filter(Boolean);
        const loaded = await Promise.all(files.map((f) => loadImg(`/api/overlays/${m.key}/${f}`)));
        if (!alive) return;
        const map = new Map();
        files.forEach((f, i) => map.set(f, loaded[i]));
        imgs.current = map;
        mRef.current = m;
        dirty.current = true;
        setRefreshing(false);
      } catch (e) { if (alive) { toastError(e); setRefreshing(false); } }
    }, 120);
    return () => { alive = false; clearTimeout(t); };
  }, [clip.id, rev]);

  // Jump to the clip when switching clips.
  useEffect(() => {
    const v = videoRef.current;
    if (v && v.readyState >= 1) { v.pause(); v.currentTime = clip.start; }
    dirty.current = true;
  }, [clip.id]);

  const draw = () => {
    const c = canvasRef.current, v = videoRef.current;
    if (!c || !v) return;
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, PREVIEW_W, PREVIEW_H);
    const m = mRef.current;
    if (v.readyState >= 2 && v.videoWidth) {
      const [sw, sh] = m?.source_size || [source.width, source.height];
      const geo = m?.geometry || computeGeometry({ kind: 'center' }, sw, sh);
      const tOut = toOutput(v.currentTime, pieces());
      const z = m ? zoomAt(tOut ?? -1, m.zooms, m.zoom_amount, m.zoom_timing) : 1;
      drawLayout(ctx, v, geo, PREVIEW_W / OW, z, v.videoWidth, v.videoHeight, sw, sh);
      if (m && tOut != null) {
        const k = (PREVIEW_W / OW) / m.scale;
        const cap = findOverlay(m.captions, tOut);
        const im = cap && imgs.current.get(cap.file);
        if (im) ctx.drawImage(im, cap.x * k, cap.y * k, cap.w * k, cap.h * k);
        if (m.heading && (m.heading.t1 == null || tOut < m.heading.t1)) {
          const hi = imgs.current.get(m.heading.file);
          if (hi) ctx.drawImage(hi, m.heading.x * k, m.heading.y * k, m.heading.w * k, m.heading.h * k);
        }
      }
    }
    if (safeRef.current) drawSafeZones(ctx, PREVIEW_W / OW);
  };

  // Render loop: draws every frame while playing, or once after anything changes.
  useEffect(() => {
    let raf;
    const tick = () => {
      const v = videoRef.current;
      if (v) {
        const ps = pieces();
        const end = ps[ps.length - 1][1];
        if (!v.paused) {
          const t = v.currentTime;
          if (t >= end - 0.03) {
            if (loopRef.current) v.currentTime = ps[0][0];
            else { v.pause(); v.currentTime = end - 0.05; }
          } else {
            for (let i = 0; i < ps.length - 1; i++) {
              if (t > ps[i][1] + 0.02 && t < ps[i + 1][0] - 0.02) { v.currentTime = ps[i + 1][0]; break; }
            }
          }
          const now = performance.now();
          if (now - lastTimeCb.current > 90) { lastTimeCb.current = now; onTime?.(v.currentTime); }
        }
        if (!v.paused || dirty.current) { draw(); dirty.current = false; }
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  // Controller for the transport bar, timeline and keyboard shortcuts.
  useEffect(() => {
    const v = () => videoRef.current;
    Object.assign(ctl, {
      play() {
        const vid = v(); if (!vid) return;
        const ps = pieces();
        if (vid.currentTime < ps[0][0] - 0.05 || vid.currentTime >= ps[ps.length - 1][1] - 0.05) vid.currentTime = ps[0][0];
        vid.play().catch(() => {});
      },
      pause() { v()?.pause(); },
      toggle() { const vid = v(); if (!vid) return; vid.paused ? ctl.play() : vid.pause(); },
      seek(t) { const vid = v(); if (!vid) return; vid.currentTime = Math.max(0, t); dirty.current = true; onTime?.(t); },
      time() { return v()?.currentTime ?? 0; },
      playing() { return !!v() && !v().paused; },
      redraw() { dirty.current = true; },
    });
  });

  return html`<div class="canvas-wrap">
    <video ref=${videoRef} class="hidden-video" src=${`/api/sources/${source.id}/video`} preload="auto" playsinline
      onLoadedData=${() => { const v = videoRef.current; if (v.currentTime < 0.01) v.currentTime = clipRef.current.start; setReady(true); dirty.current = true; }}
      onSeeked=${() => { dirty.current = true; onTime?.(videoRef.current.currentTime); }}
      onPlay=${() => onState?.(true)} onPause=${() => onState?.(false)}
      onError=${() => setVideoErr("Your browser can't play this video file. Try Retry processing from the Library, which makes a playable copy.")}></video>
    <canvas ref=${canvasRef} width=${PREVIEW_W} height=${PREVIEW_H} onClick=${() => ctl.toggle?.()} aria-label="9:16 preview. Click to play or pause."></canvas>
    ${videoErr ? html`<div class="loading-veil" style="padding:20px;text-align:center">${videoErr}</div>`
      : !ready ? html`<div class="loading-veil">Loading video…</div>` : null}
    ${refreshing && ready ? html`<span class="pill" style="position:absolute;top:8px;right:8px">Updating…</span>` : null}
  </div>`;
}
