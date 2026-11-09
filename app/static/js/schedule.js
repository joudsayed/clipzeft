// Posting schedule: drag exported clips onto a week calendar, plus the "Up next" strip above it.
import {
  html, useState, useEffect, useRef, post, patch, toast, toastError, copyText, useNow, Heading, plainHeading,
  fmtClock, fmtDay,
} from './lib.js';

const HOUR = 32;          // calendar pixels per hour
const CHIP_H = 40;        // height of a scheduled clip on the calendar
const SNAP_MIN = 15;      // drops snap to quarter hours
const MIME = 'application/x-clipzeft-export';
const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function startOfWeek(d) {
  const x = new Date(d);
  x.setHours(0, 0, 0, 0);
  x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); // weeks start on Monday
  return x;
}
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const sameDay = (a, b) => a.toDateString() === b.toDateString();
const pad = (n) => String(n).padStart(2, '0');
// Hour labels and times follow the Mac's own 12/24-hour setting.
const hourLabel = (h) => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: 'numeric' });
const minuteLabel = (m) => new Date(2000, 0, 1, 0, m).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const toLocalInput = (ts) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const nextHour = () => { const d = new Date(); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1); return d.getTime() / 1000; };

/** "in 2 h 15 min", "45 min", "3 days" */
export function fmtRel(sec) {
  sec = Math.abs(sec);
  if (sec < 3600) return `${Math.max(1, Math.round(sec / 60))} min`;
  if (sec < 10 * 3600) { const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60); return m ? `${h} h ${m} min` : `${h} h`; }
  if (sec < 2 * 86400) return `${Math.round(sec / 3600)} h`;
  const d = Math.round(sec / 86400);
  return `${d} day${d > 1 ? 's' : ''}`;
}
function whenLabel(ts, now) {
  const diff = ts - now;
  if (diff > 60) return { text: `in ${fmtRel(diff)}`, cls: diff < 900 ? 'soon' : '' };
  if (diff > -120) return { text: 'now', cls: 'soon' };
  return { text: `${fmtRel(diff)} late`, cls: 'late' };
}

async function schedule(id, ts, onChange) {
  try {
    await patch(`/api/exports/${id}`, { scheduled_at: ts });
    onChange();
  } catch (e) { toastError(e); }
}

/** Platform picker + "Posted" button: logs the post and starts the 30-minute submission timer. */
export function MarkPosted({ x, settings, onDone }) {
  const [platform, setPlatform] = useState(settings?.platforms?.[0] || 'TikTok');
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    try {
      await post('/api/posts', { export_id: x.id, platform });
      toast(`Marked as posted on ${platform}. Submit the link within 30 minutes.`);
      onDone();
    } catch (e) { toastError(e); }
    setBusy(false);
  }
  return html`<div class="row">
    <select class="select-sm" value=${platform} onChange=${(e) => setPlatform(e.target.value)} aria-label="Platform">
      ${(settings?.platforms || ['TikTok']).map((p) => html`<option value=${p}>${p}</option>`)}
    </select>
    <button class=${'btn sm primary' + (busy ? ' loading' : '')} disabled=${busy} onClick=${go}>Posted</button>
  </div>`;
}

// ------------------------------------------------------------------ Up next
export function UpNext({ exports, settings, onChange }) {
  const now = useNow(30000);
  const upcoming = exports.filter((x) => x.scheduled_at && !x.posts.length).sort((a, b) => a.scheduled_at - b.scheduled_at);
  const next = upcoming.slice(0, 2);
  const more = upcoming.length - next.length;
  return html`<section class="panel upnext" aria-label="Up next">
    <div class="upnext-head">
      <h2>Up next</h2>
      ${more > 0 ? html`<span class="small faint">${more} more scheduled</span>` : null}
    </div>
    ${next.length ? html`<div class="upnext-grid">
      ${next.map((x) => {
        const w = whenLabel(x.scheduled_at, now);
        return html`<div class=${'upnext-item ' + w.cls} key=${x.id}>
          ${x.poster_path ? html`<img class="upnext-poster" src=${`/api/exports/${x.id}/poster`} alt="" />` : html`<span class="upnext-poster"></span>`}
          <div class="grow" style="min-width:0">
            <div class="heading-txt ellipsis-2"><${Heading} text=${x.heading || 'Untitled clip'} /></div>
            <div class="small"><b>${fmtDay(x.scheduled_at)}, ${fmtClock(x.scheduled_at)}</b>
              <span class=${'when ' + w.cls}> · ${w.text}</span></div>
          </div>
          <button class="btn sm" onClick=${() => { copyText(x.post_text); toast('Post text copied'); }}>Copy text</button>
          <${MarkPosted} x=${x} settings=${settings} onDone=${onChange} />
        </div>`;
      })}
    </div>` : html`<p class="small muted">Nothing scheduled. Drag a clip from <b>Ready to post</b> onto the calendar below.</p>`}
  </section>`;
}

// ------------------------------------------------------------------ calendar
function ClipMenu({ x, pos, settings, onClose, onChange }) {
  const [value, setValue] = useState(toLocalInput(x.scheduled_at || nextHour()));
  const ref = useRef();
  useEffect(() => {
    const away = (e) => { if (ref.current && !ref.current.contains(e.target)) onClose(); };
    const esc = (e) => { if (e.key === 'Escape') onClose(); };
    setTimeout(() => addEventListener('pointerdown', away), 0);
    addEventListener('keydown', esc);
    return () => { removeEventListener('pointerdown', away); removeEventListener('keydown', esc); };
  }, []);
  const save = () => {
    const ts = new Date(value).getTime() / 1000;
    if (!ts) return toast('Pick a date and time.', 'error');
    if (ts < Date.now() / 1000 - 60) return toast('Pick a time that hasn’t passed yet.', 'error');
    schedule(x.id, ts, onChange);
    onClose();
  };
  const posted = x.posts.length > 0;
  return html`<div class="cal-pop" ref=${ref} style=${{ left: pos.x + 'px', top: pos.y + 'px' }} role="dialog" aria-label="Clip schedule">
    <div class="heading-txt"><${Heading} text=${x.heading || 'Untitled clip'} /></div>
    ${posted ? html`<span class="pill accent" style="align-self:flex-start">Posted</span>` : null}
    <label class="field"><span>Post at</span>
      <input type="datetime-local" value=${value} min=${toLocalInput(Date.now() / 1000)} onInput=${(e) => setValue(e.target.value)} />
    </label>
    <div class="row">
      <button class="btn sm primary" onClick=${save}>${x.scheduled_at ? 'Save time' : 'Schedule'}</button>
      ${x.scheduled_at ? html`<button class="btn sm ghost" onClick=${() => { schedule(x.id, null, onChange); onClose(); }}>Unschedule</button>` : null}
    </div>
    <hr class="divider" />
    <div class="row wrap">
      <button class="btn sm" onClick=${() => { copyText(x.post_text); toast('Post text copied'); }}>Copy post text</button>
      <button class="btn sm ghost" onClick=${() => post(`/api/exports/${x.id}/reveal`).catch(toastError)}>Show in Finder</button>
    </div>
    ${!posted ? html`<${MarkPosted} x=${x} settings=${settings} onDone=${() => { onClose(); onChange(); }} />` : null}
  </div>`;
}

function layoutDay(items) {
  // Side-by-side lanes for clips scheduled close together on the same day.
  const laneEnds = [];
  const placed = items.map((x) => {
    const d = new Date(x.scheduled_at * 1000);
    const top = (d.getHours() + d.getMinutes() / 60) * HOUR;
    let lane = laneEnds.findIndex((end) => end <= top + 1);
    if (lane < 0) { lane = laneEnds.length; laneEnds.push(0); }
    laneEnds[lane] = top + CHIP_H;
    return { x, top, lane };
  });
  return { placed, lanes: Math.max(1, laneEnds.length) };
}

export function ScheduleBoard({ exports, settings, onChange }) {
  const [weekStart, setWeekStart] = useState(() => startOfWeek(new Date()));
  const [ghost, setGhost] = useState(null);       // { day, minutes } while dragging over the calendar
  const [dragId, setDragId] = useState(null);
  const [trayOver, setTrayOver] = useState(false);
  const [menu, setMenu] = useState(null);         // { id, x, y }
  const nowSec = useNow(60000);
  const scrollRef = useRef(), wrapRef = useRef();
  const days = [...Array(7)].map((_, i) => addDays(weekStart, i));
  const weekEnd = addDays(weekStart, 7);
  const today = new Date(nowSec * 1000);

  const ready = exports.filter((x) => !x.scheduled_at && !x.posts.length && x.exists);
  const inWeek = exports.filter((x) => x.scheduled_at && x.scheduled_at * 1000 >= weekStart && x.scheduled_at * 1000 < weekEnd)
    .sort((a, b) => a.scheduled_at - b.scheduled_at);

  // Scroll to the morning (or the earliest clip this week) when the week changes.
  useEffect(() => {
    const first = inWeek[0] ? new Date(inWeek[0].scheduled_at * 1000).getHours() : 9;
    if (scrollRef.current) scrollRef.current.scrollTop = Math.max(0, Math.min(first, 9) - 1) * HOUR;
  }, [weekStart.getTime()]);

  const dragStart = (x) => (e) => {
    e.dataTransfer.setData(MIME, x.id);
    e.dataTransfer.setData('text/plain', plainHeading(x.heading) || 'clip');
    e.dataTransfer.effectAllowed = 'move';
    setDragId(x.id);
    setMenu(null);
  };
  const dragEnd = () => { setDragId(null); setGhost(null); setTrayOver(false); };
  const ours = (e) => [...(e.dataTransfer?.types || [])].includes(MIME);
  const minutesAt = (e, col) => {
    const m = ((e.clientY - col.getBoundingClientRect().top) / HOUR) * 60;
    return Math.max(0, Math.min(24 * 60 - SNAP_MIN, Math.round(m / SNAP_MIN) * SNAP_MIN));
  };
  const dropTs = (day, minutes) => { const d = new Date(days[day]); d.setMinutes(minutes); return d.getTime() / 1000; };

  const openMenu = (x, e) => {
    const wrap = wrapRef.current.getBoundingClientRect();
    const r = e.currentTarget.getBoundingClientRect();
    const left = Math.min(r.left - wrap.left, wrap.width - 296);
    setMenu({ id: x.id, x: Math.max(8, left), y: r.bottom - wrap.top + 6 });
  };
  const menuItem = menu && exports.find((x) => x.id === menu.id);

  const label = `${weekStart.toLocaleDateString([], { day: 'numeric', month: 'short' })} – ${addDays(weekStart, 6).toLocaleDateString([], { day: 'numeric', month: 'short' })}`;

  return html`<section class="panel schedule" ref=${wrapRef} aria-label="Posting schedule">
    <div class=${'tray' + (trayOver ? ' drop-ok' : '')}
      onDragOver=${(e) => { if (ours(e)) { e.preventDefault(); setTrayOver(true); } }}
      onDragLeave=${(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setTrayOver(false); }}
      onDrop=${(e) => { e.preventDefault(); setTrayOver(false); const id = e.dataTransfer.getData(MIME); if (id) schedule(id, null, onChange); }}>
      <div class="tray-head"><h3>Ready to post</h3><span class="small faint">${ready.length}</span></div>
      <div class="tray-list">
        ${ready.length ? ready.map((x) => html`<div key=${x.id} class=${'tray-card' + (dragId === x.id ? ' dragging' : '')}
            draggable="true" onDragStart=${dragStart(x)} onDragEnd=${dragEnd} title="Drag onto the calendar">
          ${x.poster_path ? html`<img class="upnext-poster" src=${`/api/exports/${x.id}/poster`} alt="" draggable="false" />` : html`<span class="upnext-poster"></span>`}
          <div style="min-width:0" class="grow">
            <div class="heading-txt small ellipsis-2"><${Heading} text=${x.heading || 'Untitled clip'} /></div>
            <button class="linkish xs" onClick=${(e) => openMenu(x, e)}>Schedule…</button>
          </div>
        </div>`) : html`<p class="small faint" style="padding:4px 6px">Exported clips that aren't scheduled or posted show up here. Drag one onto a day and time.</p>`}
      </div>
    </div>

    <div class="cal">
      <div class="cal-toolbar">
        <h2 class="grow">Posting schedule</h2>
        <span class="small muted mono">${label}</span>
        <button class="btn sm ghost icon" aria-label="Previous week" onClick=${() => setWeekStart(addDays(weekStart, -7))}>‹</button>
        <button class="btn sm" onClick=${() => setWeekStart(startOfWeek(new Date()))}>Today</button>
        <button class="btn sm ghost icon" aria-label="Next week" onClick=${() => setWeekStart(addDays(weekStart, 7))}>›</button>
      </div>
      <div class="cal-days">
        <span></span>
        ${days.map((d, i) => html`<span class=${'cal-day' + (sameDay(d, today) ? ' today' : '')}>${DAY_NAMES[i]} <b>${d.getDate()}</b></span>`)}
      </div>
      <div class="cal-body" ref=${scrollRef}>
        <div class="cal-grid" style=${{ height: 24 * HOUR + 'px' }}>
          ${[...Array(24)].map((_, h) => html`<i class="cal-line" style=${{ top: h * HOUR + 'px' }}></i>`)}
          <div class="cal-gutter">${[...Array(24)].map((_, h) => html`<span style=${{ top: h * HOUR + 'px' }}>${hourLabel(h)}</span>`)}</div>
          ${days.map((d, i) => {
            const isToday = sameDay(d, today);
            const past = d < new Date(today.getFullYear(), today.getMonth(), today.getDate());
            const { placed, lanes } = layoutDay(inWeek.filter((x) => sameDay(new Date(x.scheduled_at * 1000), d)));
            const nowTop = (today.getHours() + today.getMinutes() / 60) * HOUR;
            return html`<div class=${'cal-col' + (past ? ' past' : '')} key=${i}
                onDragOver=${(e) => { if (ours(e)) { e.preventDefault(); setGhost({ day: i, minutes: minutesAt(e, e.currentTarget) }); } }}
                onDragLeave=${(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setGhost(null); }}
                onDrop=${(e) => {
                  e.preventDefault();
                  const id = e.dataTransfer.getData(MIME);
                  const ts = dropTs(i, minutesAt(e, e.currentTarget));
                  setGhost(null);
                  if (!id) return;
                  if (ts < Date.now() / 1000 - 60) { toast('Pick a time that hasn’t passed yet.', 'error'); return; }
                  schedule(id, ts, onChange);
                }}>
              ${isToday ? html`<i class="cal-past" style=${{ height: nowTop + 'px' }}></i><i class="cal-now" style=${{ top: nowTop + 'px' }}></i>` : null}
              ${placed.map(({ x, top, lane }) => {
                const posted = x.posts.length > 0;
                return html`<button key=${x.id} type="button"
                  class=${'chip' + (posted ? ' posted' : '') + (dragId === x.id ? ' dragging' : '') + (menu?.id === x.id ? ' open' : '')}
                  style=${{ top: top + 'px', left: `calc(${(lane / lanes) * 100}% + 2px)`, width: `calc(${100 / lanes}% - 4px)` }}
                  draggable=${!posted} onDragStart=${dragStart(x)} onDragEnd=${dragEnd} onClick=${(e) => openMenu(x, e)}
                  title=${plainHeading(x.heading)}>
                  <span class="t">${posted ? '✓ ' : ''}${fmtClock(x.scheduled_at)}</span>
                  <span class="h">${plainHeading(x.heading) || 'Untitled clip'}</span>
                </button>`;
              })}
              ${ghost && ghost.day === i ? html`<i class="cal-ghost" style=${{ top: (ghost.minutes / 60) * HOUR + 'px' }}><span>${minuteLabel(ghost.minutes)}</span></i>` : null}
            </div>`;
          })}
        </div>
      </div>
    </div>
    ${menuItem ? html`<${ClipMenu} key=${menuItem.id} x=${menuItem} pos=${menu} settings=${settings} onClose=${() => setMenu(null)} onChange=${onChange} />` : null}
  </section>`;
}
