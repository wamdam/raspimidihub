/**
 * Rack-view interaction engine (imperative).
 *
 * Owns the SVG cable layer and every dynamic visual on the rack:
 * drawing/animating cables, port-activity LEDs, the patch gestures
 * (tap-tap + drag with edge auto-scroll), the peek/spread/sticky
 * highlight, and the drag-over "insert here" ripple. It mutates classes
 * directly on the Preact-rendered jacks; see pages/rack.js for why that
 * doesn't fight Preact's diff.
 *
 * The host (RackView) assigns `engine.ctx` every render with the latest
 * { devices, connections, portMap, deviceKey, midiRates, clockQuarters,
 *   clockSources, onToggle, getCellMenuItems, getHeaderMenuItems,
 *   showContextMenu }. The engine reads ctx at draw/event time, so it
 * always sees current data and clipboard-aware menu builders.
 *
 * Connect/disconnect/filter/clipboard all route through the callbacks
 * RoutingPage already uses for the matrix — this engine adds no new
 * server semantics, only the gestures that drive them.
 */

const SVGNS = 'http://www.w3.org/2000/svg';
const HOLD_MS = 350;          // press-hold → peek
const DEVICE_HOLD_MS = 400;   // press-hold on faceplate → device menu.
                              // Kept under the browser's own ~500ms long-press
                              // so our menu opens before the native gesture
                              // (which fires pointercancel + a haptic) can win.
const DRAG_THRESH = 8;        // px before a jack press becomes a drag
const HOLD_MOVE_TOL = 18;     // px of finger wobble tolerated during a device long-press
                              // (a real scroll moves much further, so it still cancels)
const UNIT_HOLD_MIN_MS = 280; // min press time before a pointercancel counts as a
                              // genuine long-press. A scroll-takeover cancel fires
                              // within ~100ms of the touch, so anything below this is
                              // a scroll, not a hold — don't open the device menu.
const EDGE = 56, MAX_SPEED = 34;
// Cable tap-target width, mirrored from style.css (.rack-cables path.hit).
// Doubles as the tolerance for cableAtPoint()'s manual distance test (we
// don't trust isPointInStroke's stroke-width — see there). Wider on touch.
const HIT_WIDTH = (typeof matchMedia === 'function'
    && matchMedia('(pointer: coarse)').matches) ? 24 : 13;

export function createRackEngine() {
    let root = null, svg = null, scrollEl = null;
    const engine = { ctx: null };

    // ---- geometry helpers -------------------------------------------
    function originRect() { return root.getBoundingClientRect(); }

    // The cable SVG's viewBox is in *unscaled* layout pixels
    // (root.scrollWidth/scrollHeight), but getBoundingClientRect()
    // returns *screen* pixels — which the spectator view scales via a
    // CSS transform on an ancestor (.spectator-stage). On the source
    // that scale is 1, but on a spectator it's <1, so rect-derived
    // anchors would shrink toward the origin and the cables criss-cross.
    // Dividing every rect-derived coord by this factor maps it back
    // into the unscaled viewBox space the paths are drawn in.
    function rootScale() {
        const w = root.offsetWidth;
        return w ? root.getBoundingClientRect().width / w : 1;
    }

    // dkey → group id, matching pages/rack.js group ids, so a cable to a
    // device hidden inside a collapsed group can anchor at the group
    // blende instead of a (non-existent) jack.
    function groupIdOf(d) {
        return d.is_plugin ? 'plugins' : d.is_network ? 'net:' + (d.remote_hub || '') : 'hardware';
    }
    function dkeyGroupMap() {
        const m = {};
        for (const d of (engine.ctx.devices || [])) m[engine.ctx.deviceKey(d)] = groupIdOf(d);
        return m;
    }

    // Resolve a jack key (`dkey:port:role`) to a point in the SVG's
    // coordinate space + the element it anchored to. Falls back to the
    // collapsed group's anchor jack when the unit isn't rendered.
    // o (originRect) and s (rootScale) are pure DOM reads that force a
    // layout flush; anchor() runs twice per cable per draw, so the hot
    // callers compute them ONCE per pass and pass them in. The defaults
    // keep stray standalone calls correct.
    function anchor(key, groupMap, o, s) {
        let el = root.querySelector(`[data-jack="${cssEsc(key)}"]`);
        if (!el || !el.offsetParent) {
            const parts = key.split(':'); parts.pop(); parts.pop();
            const dkey = parts.join(':');
            const gid = groupMap[dkey];
            if (gid) {
                const g = root.querySelector(`[data-ganchor="${cssEsc(gid)}"]`);
                if (g && g.offsetParent) el = g;
            }
        }
        if (!el || !el.offsetParent) return null;
        if (o === undefined) o = originRect();
        if (s === undefined) s = rootScale();
        const b = el.getBoundingClientRect();
        return {
            x: (b.left + b.width / 2 - o.left) / s,
            y: (b.top + b.height / 2 - o.top) / s,
            el,
        };
    }
    // CSS.escape isn't safe for attribute *values* with colons in all
    // engines via template; quote-escaping is enough here (keys are our
    // own ascii). Kept tiny on purpose.
    function cssEsc(s) { return s.replace(/"/g, '\\"'); }

    // ---- cable path (hanging, Reason-style deep sag) ----------------
    function hangCps(a, b, idx) {
        const dist = Math.hypot(b.x - a.x, b.y - a.y);
        // Sag scales with cable length (small floor): a short patch
        // barely dips, a long run hangs deep. The per-cable term is
        // proportional to length too — so parallel long cables separate
        // without puffing up short ones (the old fixed +70/+jitter made
        // everything sag the same).
        const sag = Math.min(300, 16 + dist * 0.42) + (idx % 5) * dist * 0.012;
        const bow = ((idx % 7) - 3) * 8;
        return { c1x: a.x + bow, c1y: a.y + sag, c2x: b.x + bow, c2y: b.y + sag };
    }
    function cpsPath(a, b, cp) {
        return `M ${a.x} ${a.y} C ${cp.c1x} ${cp.c1y}, ${cp.c2x} ${cp.c2y}, ${b.x} ${b.y}`;
    }
    function mk(tag, attrs) {
        const el = document.createElementNS(SVGNS, tag);
        for (const k in attrs) el.setAttribute(k, attrs[k]);
        return el;
    }

    // ---- connection ↔ key helpers -----------------------------------
    // A connection is flagged `offline` when EITHER endpoint is offline,
    // and the API keys it by stable_id on both ends. But the *other*
    // endpoint may still be online — its jack is rendered keyed by
    // client_id (`c<id>`), not stable_id (`s:<sid>`). Resolve each
    // endpoint to the online client-key when that device is currently
    // present, else the offline ghost's stable-key. Without this a
    // half-offline cable (e.g. an offline network device → a live local
    // synth) finds no anchor for the live side and vanishes — the matrix
    // still shows it muted because it looks up the cell by both keys.
    function dkeyForStable(sid) {
        for (const d of (engine.ctx.devices || []))
            if (d.stable_id === sid && d.client_id != null) return 'c' + d.client_id;
        return 's:' + sid;
    }
    function srcKeyOf(c) { return (c.offline ? dkeyForStable(c.src_stable_id) : 'c' + c.src_client) + ':' + c.src_port + ':out'; }
    function dstKeyOf(c) { return (c.offline ? dkeyForStable(c.dst_stable_id) : 'c' + c.dst_client) + ':' + c.dst_port + ':in'; }
    function srcStableOf(c) { return c.offline ? c.src_stable_id : srcStableFromClient(c.src_client); }
    function srcStableFromClient(cid) {
        for (const d of (engine.ctx.devices || [])) if (d.client_id === cid) return d.stable_id;
        return '' + cid;
    }
    function connId(c) {
        if (c.id) return c.id;
        return c.offline
            ? `offline:${c.src_stable_id}:${c.src_port}|${c.dst_stable_id}:${c.dst_port}`
            : `${c.src_client}:${c.src_port}-${c.dst_client}:${c.dst_port}`;
    }
    function cableColor(stableId, portId) {
        const s = (stableId || '') + ':' + portId;
        let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
        return `hsl(${h % 360} 75% 60%)`;
    }

    // Descriptors for a connection's two endpoints, for the cell menu.
    function endpointDescs(c) {
        return { src: engine.ctx.portMap[srcKeyOf(c)] || null, dst: engine.ctx.portMap[dstKeyOf(c)] || null };
    }

    // ---- draw all cables --------------------------------------------
    let selectedConn = null;
    function drawCables() {
        if (!svg || !root || !engine.ctx) return;
        // remember an active sticky peek so a structural redraw doesn't
        // leave everything dimmed (see peekJack restore at the end).
        const prevPeek = svg.classList.contains('peek') ? peekKey : null;
        spreadItems = null; peekKey = null;
        svg.classList.remove('peek');
        svg.innerHTML = '';
        // A structural redraw means Preact rebuilt the jack/unit DOM, so
        // the applied-state caches refer to gone elements — clear them so
        // the updateActivity() at the end re-applies classes to the fresh
        // ones instead of skipping them as "unchanged".
        jackAct = {};
        unitAct = {};

        const w = root.scrollWidth || root.clientWidth, h = root.scrollHeight || root.clientHeight;
        svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
        svg.style.width = w + 'px'; svg.style.height = h + 'px';

        const groupMap = dkeyGroupMap();
        const o = originRect(), s = rootScale();
        const dots = [];
        (engine.ctx.connections || []).forEach((c, idx) => {
            const a = anchor(srcKeyOf(c), groupMap, o, s);
            const b = anchor(dstKeyOf(c), groupMap, o, s);
            if (!a || !b || a.el === b.el) return;     // both inside one collapsed group
            const cp = hangCps(a, b, idx);
            const d = cpsPath(a, b, cp);
            const color = cableColor(srcStableOf(c), c.src_port);
            const id = connId(c);
            const offline = !!c.offline;
            const wire = mk('path', { d, class: 'wire' + (offline ? ' offline' : '') + (selectedConn === id ? ' sel' : ''), stroke: color });
            wire.style.color = color; wire.dataset.conn = id;
            const hit = mk('path', { d, class: 'hit', 'stroke-width': HIT_WIDTH }); hit.dataset.conn = id;
            svg.appendChild(wire); svg.appendChild(hit);
            svg.appendChild(mk('circle', { cx: a.x, cy: a.y, r: 7, class: 'plug', fill: color, 'data-conn': id }));
            svg.appendChild(mk('circle', { cx: b.x, cy: b.y, r: 7, class: 'plug', fill: color, 'data-conn': id }));
            if (c.filtered || (c.mappings && c.mappings.length)) {
                const mid = wire.getPointAtLength(wire.getTotalLength() / 2);
                dots.push(makeFilterBadge(c, mid.x, mid.y));
            }
        });
        dots.forEach(d => svg.appendChild(d));

        if (prevPeek) { const el = jackForKey(prevPeek); if (el) peekJack(el, true, true, true); }
        updateActivity();   // freshly-drawn jacks need their LED/clock classes
    }

    function makeFilterBadge(c, x, y) {
        const g = mk('g', { class: 'fdot', 'data-conn': connId(c), transform: `translate(${x} ${y})` });
        g.appendChild(mk('circle', { r: 8.5, class: 'fdot-bg' }));
        g.appendChild(mk('path', { class: 'fdot-glyph', d: 'M -5 -4.2 L 5 -4.2 L 1.5 0.3 L 1.5 4.6 L -1.5 4.6 L -1.5 0.3 Z' }));
        g.addEventListener('click', (e) => { e.stopPropagation(); openCableMenu(c, e.clientX, e.clientY); });
        return g;
    }

    // ---- activity (LEDs + clock) ------------------------------------
    const beatSeen = {};
    const beatSeenUnit = {};
    // Last-applied steady-state activity flags per element, so
    // updateActivity (which runs on every clock-quarter + midi-rates
    // tick) only writes to the DOM when a value actually changes. Without
    // this it re-toggled live/clock classes on every jack each tick —
    // ~225 mutation records/sec vs the matrix's ~1, which heats phones in
    // the rack view. Cleared on a structural redraw (fresh DOM elements).
    let jackAct = {};   // jackKey -> applied "live?/clock?" signature
    let unitAct = {};   // client  -> applied "sending?/warn?" signature
    function updateActivity() {
        if (!root || !engine.ctx) return;
        const rates = engine.ctx.midiRates || {};
        const clockIds = engine.ctx.clockSources ? Object.keys(engine.ctx.clockSources).map(Number) : [];
        const quarters = engine.ctx.clockQuarters || {};
        // Per-device clock-status LED on the unit head: green = effective
        // sender, orange = one of ≥2 effective senders. Unlike the matrix
        // (which keeps a near-invisible ghost for blocked senders), the
        // rack has room to simply omit the LED for a blocked source — it
        // drives nothing, so showing nothing is clearer. Blink replays on
        // each new quarter (reflow-restart, like the jacks).
        const blockedById = {};
        for (const d of (engine.ctx.devices || [])) {
            if (d.client_id != null && d.clock_blocked) blockedById[d.client_id] = true;
        }
        const multiEffective = clockIds.filter(id => !blockedById[id]).length > 1;
        for (const unit of root.querySelectorAll('.unit[data-client]')) {
            const icon = unit.querySelector('.u-clock');
            if (!icon) continue;
            const c = unit.dataset.client;
            const cid = c === '' ? null : Number(c);
            // Effective sender only — blocked sources are hidden entirely.
            const sends = cid != null && clockIds.includes(cid) && !blockedById[cid];
            const warn = sends && multiEffective;
            // Only touch the DOM when the steady state changed (see jackAct).
            const sig = sends ? (warn ? 'sw' : 's') : '';
            if (unitAct[c] !== sig) {
                unitAct[c] = sig;
                icon.classList.toggle('sending', sends);
                icon.classList.toggle('clock-warn', warn);
                if (!sends) icon.classList.remove('beat');
            }
            if (!sends) continue;
            const q = quarters[cid];
            if (q && beatSeenUnit[cid] !== q) {
                beatSeenUnit[cid] = q;
                icon.classList.remove('beat'); void icon.offsetWidth; icon.classList.add('beat');
            }
        }
        for (const jack of root.querySelectorAll('.jack[data-jack]')) {
            const key = jack.dataset.jack;
            const parts = key.split(':'); const role = parts.pop(); const port = parts.pop();
            const dkey = parts.join(':');
            const cid = dkey[0] === 'c' ? Number(dkey.slice(1)) : null;
            const rate = cid != null ? rates[cid + ':' + port] : 0;
            const live = !!rate;
            // Clock: source (out) jacks of a clock-sending device get a
            // steady ring; a quarter-note tick replays a one-shot pulse.
            const isClock = role === 'out' && cid != null && clockIds.includes(cid);
            const sig = (live ? 'l' : '') + (isClock ? 'c' : '');
            if (jackAct[key] !== sig) {
                jackAct[key] = sig;
                jack.classList.toggle('live', live);
                jack.classList.toggle('clock', isClock);
                if (!isClock) jack.classList.remove('clock-beat');
            }
            if (!isClock) continue;
            const q = quarters[cid];
            if (q && beatSeen[key] !== q) {
                beatSeen[key] = q;
                jack.classList.remove('clock-beat'); void jack.offsetWidth; jack.classList.add('clock-beat');
            }
        }
    }

    // ---- magnet spread (radial fan at the shared jack) --------------
    let spreadItems = null;
    function startSpread(ids, instant) {
        endSpread();
        const items = [];
        const groupMap = dkeyGroupMap();
        const o = originRect(), s = rootScale();
        (engine.ctx.connections || []).forEach((c, idx) => {
            const id = connId(c); if (!ids.has(id)) return;
            const wire = svg.querySelector(`path.wire[data-conn="${cssEsc(id)}"]`);
            const hit = svg.querySelector(`path.hit[data-conn="${cssEsc(id)}"]`);
            if (!wire || !hit) return;
            const a = anchor(srcKeyOf(c), groupMap, o, s), b = anchor(dstKeyOf(c), groupMap, o, s);
            if (!a || !b || a.el === b.el) return;
            const fdot = svg.querySelector(`g.fdot[data-conn="${cssEsc(id)}"]`);
            items.push({ a, b, idx, wire, hit, fdot });
        });
        if (!items.length) return;
        items.forEach(it => { it.base = hangCps(it.a, it.b, it.idx); it.target = { ...it.base }; });
        const sharedA = items.every(it => it.a.el === items[0].a.el);
        const sharedB = items.every(it => it.b.el === items[0].b.el);
        if (sharedA || sharedB) {
            const S = sharedA ? items[0].a : items[0].b;
            const free = it => sharedA ? it.b : it.a;
            items.forEach(it => { const F = free(it); it.ang = Math.atan2(F.y - S.y, F.x - S.x); });
            items.sort((p, q) => p.ang - q.ang);
            const n = items.length, span = Math.min(2.5, 0.7 + n * 0.24);
            items.forEach((it, i) => {
                const F = free(it), dist = Math.hypot(F.x - S.x, F.y - S.y);
                const frac = n > 1 ? i / (n - 1) - 0.5 : 0;
                const dep = Math.PI / 2 + frac * span, r = Math.min(200, 60 + dist * 0.22);
                const fx = S.x + Math.cos(dep) * r, fy = S.y + Math.sin(dep) * r;
                if (sharedA) { it.target.c1x = fx; it.target.c1y = fy; }
                else { it.target.c2x = fx; it.target.c2y = fy; }
            });
        } else {
            items.forEach((it, i) => {
                const s = i - (items.length - 1) / 2;
                it.target.c1x += s * 68; it.target.c2x += s * 68;
                it.target.c1y += Math.abs(s) * 26; it.target.c2y += Math.abs(s) * 26;
            });
        }
        spreadItems = items;
        if (instant) { applyCps(items, 1); return; }
        animateSpread(items, 0, 1, true);
    }
    function endSpread() { if (spreadItems) { animateSpread(spreadItems, 1, 0, false); spreadItems = null; } }
    function applyCps(items, f) {
        for (const it of items) {
            if (!it.wire.isConnected) continue;
            const cp = {
                c1x: it.base.c1x + (it.target.c1x - it.base.c1x) * f,
                c1y: it.base.c1y + (it.target.c1y - it.base.c1y) * f,
                c2x: it.base.c2x + (it.target.c2x - it.base.c2x) * f,
                c2y: it.base.c2y + (it.target.c2y - it.base.c2y) * f,
            };
            const d = cpsPath(it.a, it.b, cp);
            it.wire.setAttribute('d', d); it.hit.setAttribute('d', d);
            if (it.fdot) { const m = it.wire.getPointAtLength(it.wire.getTotalLength() / 2); it.fdot.setAttribute('transform', `translate(${m.x} ${m.y})`); }
        }
    }
    function animateSpread(items, from, to, overshoot) {
        let start = null;
        function frame(ts) {
            if (start === null) start = ts;
            const t = Math.min(1, (ts - start) / 280);
            const c1 = 1.70158, c3 = c1 + 1;
            const e = overshoot ? 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2) : 1 - Math.pow(1 - t, 3);
            applyCps(items, from + (to - from) * e);
            if (t < 1) requestAnimationFrame(frame);
        }
        requestAnimationFrame(frame);
    }

    // ---- peek (highlight a jack's cables) ----------------------------
    let peekKey = null, stickyKey = null;
    // Spectator mirroring: the source publishes its current peeked jack
    // (engine.onPeek) so a watcher re-runs the same peek/spread locally
    // (engine.applyRemotePeek). remoteApplying guards the source-side
    // notify from firing while we're applying an incoming value.
    let remoteApplying = false, lastPeekNotified;
    function notifyPeek() {
        if (remoteApplying) return;
        const k = peekKey || null;
        if (k === lastPeekNotified) return;
        lastPeekNotified = k;
        if (engine.onPeek) { try { engine.onPeek(k); } catch {} }
    }
    function jackForKey(key) {
        return key && key.startsWith('g:')
            ? root.querySelector(`[data-ganchor="${cssEsc(key.slice(2))}"]`)
            : root.querySelector(`[data-jack="${cssEsc(key)}"]`);
    }
    function jackKey(el) { return el.dataset.jack || ('g:' + el.dataset.ganchor); }
    function connsForJack(el) {
        const conns = engine.ctx.connections || [];
        if (el.dataset.ganchor) {
            const gid = el.dataset.ganchor, groupMap = dkeyGroupMap();
            const inG = (dk) => groupMap[dk] === gid;
            return conns.filter(c => inG(srcDkey(c)) !== inG(dstDkey(c)));
        }
        const key = el.dataset.jack;
        const parts = key.split(':'); const role = parts.pop(); const port = parts.pop(); const dkey = parts.join(':');
        return conns.filter(c => role === 'out'
            ? (srcDkey(c) === dkey && c.src_port === Number(port))
            : (dstDkey(c) === dkey && c.dst_port === Number(port)));
    }
    function srcDkey(c) { return c.offline ? dkeyForStable(c.src_stable_id) : 'c' + c.src_client; }
    function dstDkey(c) { return c.offline ? dkeyForStable(c.dst_stable_id) : 'c' + c.dst_client; }

    // allowEmpty: when a port is deliberately SELECTED (tap/hold/sticky)
    // we enter peek even if it has no cables — so everything mutes,
    // making "nothing connected here" obvious. Hover (transient preview)
    // passes allowEmpty falsy, so sweeping over empty ports does nothing.
    // Every peek state change (hover, tap-select, hold, sticky restore)
    // funnels through this wrapper so the source mirrors it to watchers.
    function peekJack(el, on, instant, allowEmpty) {
        peekJackImpl(el, on, instant, allowEmpty);
        notifyPeek();
    }
    function peekJackImpl(el, on, instant, allowEmpty) {
        const key = on ? jackKey(el) : null;
        if (on && peekKey === key) return;
        endSpread();
        svg.querySelectorAll('.hl').forEach(x => x.classList.remove('hl'));
        peekKey = key;
        const conns = on ? connsForJack(el) : [];
        if (!on || (!conns.length && !allowEmpty)) {
            svg.classList.remove('peek'); peekKey = null;
            if (on && key === stickyKey) stickyKey = null;
            return;
        }
        svg.classList.add('peek');
        if (conns.length) {
            const ids = new Set(conns.map(connId));
            svg.querySelectorAll('[data-conn]').forEach(x => { if (ids.has(x.dataset.conn)) x.classList.add('hl'); });
            startSpread(ids, instant);
        }
        // empty + allowEmpty: peek on, nothing highlighted → all cables muted
    }
    function applySticky() {
        if (!stickyKey) return;
        const el = jackForKey(stickyKey);
        if (el) peekJack(el, true, false, true); else stickyKey = null;
    }

    // ---- long-press affordance (growing ring at the touch point) ----
    // Tells the user a hold is registering and something will follow.
    // Appears only after a short delay so a quick tap (patch) doesn't
    // flash it; the ring finishes growing right as the hold fires.
    let holdRing = null, holdRingTimer = null;
    function showHoldRing(x, y, dur) {
        hideHoldRing();
        holdRingTimer = setTimeout(() => {
            if (!holdRing) { holdRing = document.createElement('div'); holdRing.className = 'rack-hold-ring'; document.body.appendChild(holdRing); }
            holdRing.style.left = x + 'px'; holdRing.style.top = y + 'px';
            holdRing.style.animation = 'none'; void holdRing.offsetWidth;   // restart
            holdRing.style.animation = `rackHoldGrow ${Math.max(140, dur - 130)}ms ease-out forwards`;
            holdRing.style.display = 'block';
        }, 130);
    }
    function hideHoldRing() {
        if (holdRingTimer) { clearTimeout(holdRingTimer); holdRingTimer = null; }
        if (holdRing) holdRing.style.display = 'none';
    }

    // ---- hold timers -------------------------------------------------
    let hold = null;       // press-hold on a jack → peek
    function startHold(el, x, y) {
        cancelHold();
        showHoldRing(x, y, HOLD_MS);
        hold = { el, active: false, timer: setTimeout(() => { hold.active = true; hideHoldRing(); peekJack(el, true, false, true); }, HOLD_MS) };
    }
    function cancelHold() { hideHoldRing(); if (hold) { clearTimeout(hold.timer); if (hold.active) { peekJack(hold.el, false); applySticky(); } hold = null; } }
    function endHold() {
        hideHoldRing();
        if (!hold) return false;
        const wasActive = hold.active; clearTimeout(hold.timer);
        if (wasActive) {
            const key = jackKey(hold.el);
            if (stickyKey === key) { stickyKey = null; peekJack(hold.el, false); }
            else stickyKey = key;
        }
        hold = null; return wasActive;
    }

    // ---- patch gestures (tap-tap + drag) ----------------------------
    let armed = null;      // { key:'dkey:port', dir:'out'|'in' }
    let drag = null;
    let unitHold = null;
    let suppressClick = false;
    const opp = d => d === 'out' ? 'in' : 'out';

    // A long-press opens the menu while the finger is still down; the
    // "compatibility click" fired on lift would otherwise land on the
    // menu's full-screen scrim (its own onClose listener) and dismiss it
    // instantly. armClickSwallow() eats that one click in the CAPTURE
    // phase — before it reaches the scrim's bubble-phase handler.
    let swallowClick = false, swallowTimer = null;
    function armClickSwallow() {
        swallowClick = true;
        clearTimeout(swallowTimer);
        swallowTimer = setTimeout(() => { swallowClick = false; }, 600);
    }
    const onClickCapture = (e) => {
        if (swallowClick) { swallowClick = false; clearTimeout(swallowTimer); e.stopPropagation(); e.preventDefault(); }
    };
    // When OUR timer opens the menu, the browser's own long-press fires
    // a `contextmenu` ~100ms later. The menu's full-screen scrim closes
    // on contextmenu, so that native event would snap the menu shut
    // right after the haptic. Swallow contextmenu in the capture phase
    // for a short window after we open, so it never reaches the scrim.
    let ctxGuard = false, ctxGuardTimer = null;
    function armCtxGuard() {
        ctxGuard = true;
        clearTimeout(ctxGuardTimer);
        ctxGuardTimer = setTimeout(() => { ctxGuard = false; }, 500);
    }
    const onContextMenuCapture = (e) => {
        if (ctxGuard) { e.preventDefault(); e.stopPropagation(); }
    };

    function setArmed(a) {
        armed = a;
        root.querySelectorAll('.jack.armed').forEach(j => j.classList.remove('armed'));
        root.querySelectorAll('.jack.target-hint').forEach(j => j.classList.remove('target-hint'));
        if (a) {
            const j = root.querySelector(`[data-jack="${cssEsc(a.key + ':' + a.dir)}"]`); if (j) j.classList.add('armed');
            root.querySelectorAll('.jack.' + opp(a.dir)).forEach(t => t.classList.add('target-hint'));
        }
    }
    function finishPatch(outKey, inKey) {
        const src = engine.ctx.portMap[outKey + ':out'] || engine.ctx.portMap[outKey];
        const dst = engine.ctx.portMap[inKey + ':in'] || engine.ctx.portMap[inKey];
        if (!src || !dst) return;
        // Same PORT to itself is the one true feedback loop; ports of
        // the same multi-port device may patch to each other.
        if (src.client_id != null && src.client_id === dst.client_id
            && src.port_id === dst.port_id) return;
        engine.ctx.onToggle(src, dst, true);
    }
    // outKey/inKey here are full data-jack strings; normalise to the
    // (source=out, dest=in) order onToggle expects.
    function patchByDir(aKey, aDir, bKey, bDir) {
        const outFull = aDir === 'out' ? aKey : bKey;     // includes :role
        const inFull = aDir === 'in' ? aKey : bKey;
        finishPatchFull(outFull, inFull);
    }
    function finishPatchFull(outFull, inFull) {
        const src = engine.ctx.portMap[outFull], dst = engine.ctx.portMap[inFull];
        if (!src || !dst) return;
        if (src.client_id != null && src.client_id === dst.client_id
            && src.port_id === dst.port_id) return;
        engine.ctx.onToggle(src, dst, true);
    }

    // ---- cable / device menu openers --------------------------------
    function openCableMenu(c, x, y) {
        const { src, dst } = endpointDescs(c);
        if (!src || !dst || !engine.ctx.getCellMenuItems) return;
        const items = engine.ctx.getCellMenuItems(src, dst, c);
        if (items && items.length) engine.ctx.showContextMenu(x, y, items);
    }
    function openDeviceMenu(dev, x, y) {
        if (!engine.ctx.getHeaderMenuItems) return;
        const item = { client_id: dev.client_id, stable_id: dev.stable_id, dev_name: dev.name,
            online: dev.online !== false, is_plugin: !!dev.is_plugin, is_bluetooth: !!dev.is_bluetooth,
            is_network: !!dev.is_network, remote_hub: dev.remote_hub || '', plugin_type: dev.plugin_type };
        const items = engine.ctx.getHeaderMenuItems(item, 'input', dev.name);
        if (items && items.length) engine.ctx.showContextMenu(x, y, items);
    }
    function deviceForUnit(unitEl) {
        const dkey = unitEl.dataset.dkey;
        return (engine.ctx.devices || []).find(d => engine.ctx.deviceKey(d) === dkey) || null;
    }

    // ---- cable hit-testing (cables have pointer-events:none) --------
    // We measure the click's distance to each cable path ourselves rather
    // than calling hit.isPointInStroke(): older WebKit/Blink ignore the
    // path's stroke-width in isPointInStroke() and test against a 1px
    // hairline regardless of CSS *or* the presentation attribute, so only
    // points dead-on the curve (e.g. the plug endpoints) ever register.
    // getTotalLength()/getPointAtLength() are SVG 1.1 and work everywhere
    // (already used for filter-badge placement). createSVGPoint() likewise
    // predates DOMPoint, which some old engines lack entirely.
    function cableAtPoint(x, y) {
        if (!svg) return null;
        const ctm = svg.getScreenCTM();
        if (!ctm) return null;
        const sp = svg.createSVGPoint(); sp.x = x; sp.y = y;
        const pt = sp.matrixTransform(ctm.inverse());   // click in viewBox user units
        const tol = HIT_WIDTH / 2 + 2;                    // half the stroke band + slack
        const hits = [...svg.querySelectorAll('path.hit')];
        const hlIds = new Set([...svg.querySelectorAll('path.wire.hl')].map(w => w.dataset.conn));
        const peeking = svg.classList.contains('peek');
        let best = null, bestD = tol;
        for (const hit of hits) {
            if (peeking && !hlIds.has(hit.dataset.conn)) continue;   // dimmed cables aren't hittable
            const bb = hit.getBBox();                                 // cheap reject: skip far cables
            if (pt.x < bb.x - tol || pt.x > bb.x + bb.width + tol ||
                pt.y < bb.y - tol || pt.y > bb.y + bb.height + tol) continue;
            const total = hit.getTotalLength();
            const step = Math.max(4, total / 120);                    // ~4px sampling along the curve
            for (let l = 0; l <= total; l += step) {
                const q = hit.getPointAtLength(l);
                const d = Math.hypot(q.x - pt.x, q.y - pt.y);
                if (d < bestD) { bestD = d; best = hit; }
            }
        }
        if (!best) return null;
        return (engine.ctx.connections || []).find(c => connId(c) === best.dataset.conn) || null;
    }

    // ---- edge auto-scroll (no visible zones; the drag just scrolls
    // when the pointer nears the scroll container's top/bottom) -------
    let rubber = null;
    // Spectator mirroring of the in-progress drag (the rubber-band before
    // a patch lands). The source emits the source-jack key + the moving
    // endpoint in *unscaled viewBox coords* (so it transfers 1:1 to the
    // watcher's identically-laid-out rack), throttled to ~30 Hz. null
    // ends the drag — the real cable then arrives via the normal
    // connection redraw. emitDrag is a no-op until a source sets onDrag.
    let remoteRubber = null, lastDragEmit = 0;
    function emitDrag(state, force) {
        if (!engine.onDrag) return;
        const now = performance.now();
        if (!force && now - lastDragEmit < 33) return;
        lastDragEmit = now;
        try { engine.onDrag(state); } catch {}
    }
    function edgeRect() {
        return scrollEl === document.scrollingElement
            ? { top: 0, bottom: innerHeight } : scrollEl.getBoundingClientRect();
    }
    function startEdgeScroll() {
        function step() {
            if (!drag || !drag.moved) return;
            const r = edgeRect(); let dy = 0;
            if (drag.y < r.top + EDGE) dy = -MAX_SPEED * (1 - (drag.y - r.top) / EDGE);
            else if (drag.y > r.bottom - EDGE) dy = MAX_SPEED * (1 - (r.bottom - drag.y) / EDGE);
            if (dy) { if (scrollEl === document.scrollingElement) scrollBy(0, dy); else scrollEl.scrollTop += dy; updateRubber(); }
            requestAnimationFrame(step);
        }
        requestAnimationFrame(step);
    }
    function updateRubber() {
        // The source anchor is fixed for the whole drag (layout doesn't
        // reflow mid-drag), so it's cached at drag start — recomputing
        // dkeyGroupMap()+anchor() every pointermove AND every scroll
        // frame was what made dragging feel sluggish. Only the endpoint
        // (and the scroll-shifted origin) move per frame.
        if (!drag || !rubber || !drag.anchor) return;
        const a = drag.anchor;
        const o = originRect(), s = drag.scale || 1;
        const bx = (drag.x - o.left) / s, by = (drag.y - o.top) / s;
        rubber.setAttribute('d', `M ${a.x} ${a.y} C ${a.x} ${a.y + 40}, ${bx} ${by + 40}, ${bx} ${by}`);
        // Transfer the free endpoint as a *fraction* of the content box,
        // not an absolute viewBox coord: a watcher's rack can lay out at a
        // different width (CSS media queries see the watcher's real window,
        // not the fixed mirror wrap), so absolute coords wouldn't line up.
        // The from-anchor is resolved locally on the watcher, so only the
        // free end needs the proportional remap.
        emitDrag({ from: drag.from + ':' + drag.dir,
            fx: bx / (root.scrollWidth || 1), fy: by / (root.scrollHeight || 1) });
    }

    // ---- pointer / mouse handlers -----------------------------------
    function inRack(e) { return e.target.closest && e.target.closest('.rack-view'); }

    const onPointerDown = (e) => {
        if (!inRack(e)) return;
        // A drag is already in progress on another finger — ignore this
        // pointer entirely so it scrolls the page natively (two-finger
        // scroll while holding a cable).
        if (drag) return;
        const j = e.target.closest('.jack');
        if (j) {
            startHold(j, e.clientX, e.clientY);
            if (!j.dataset.jack) return;                 // group anchor: peek only
            e.preventDefault();
            // Capture the pointer on the jack so the whole drag honours
            // the jack's `touch-action: none` — without this the browser
            // hijacks the move for page-scroll once the finger leaves
            // the jack and fires pointercancel, aborting the drag.
            try { j.setPointerCapture(e.pointerId); } catch {}
            const parts = j.dataset.jack.split(':'); const dir = parts.pop();
            drag = { from: parts.join(':'), dir, startX: e.clientX, startY: e.clientY, moved: false, x: e.clientX, y: e.clientY, captureEl: j, pointerId: e.pointerId };
            return;
        }
        const u = e.target.closest('.unit');
        if (u && !inEarZone(u, e.clientX)) {
            cancelUnitHold();
            const dev = deviceForUnit(u);
            showHoldRing(e.clientX, e.clientY, DEVICE_HOLD_MS);
            unitHold = { x: e.clientX, y: e.clientY, downT: performance.now(), fired: false, dev, timer: setTimeout(() => {
                unitHold.fired = true; hideHoldRing(); armCtxGuard(); if (dev) openDeviceMenu(dev, unitHold.x, unitHold.y);
            }, DEVICE_HOLD_MS) };
        }
    };
    function inEarZone(u, x) { const r = u.getBoundingClientRect(); return x < r.left + 46 || x > r.right - 46; }
    function cancelUnitHold() { hideHoldRing(); if (unitHold) { clearTimeout(unitHold.timer); unitHold = null; } }

    const onPointerMove = (e) => {
        if (unitHold && !unitHold.fired && Math.hypot(e.clientX - unitHold.x, e.clientY - unitHold.y) > HOLD_MOVE_TOL) cancelUnitHold();
        if (!drag) return;
        if (e.pointerId !== drag.pointerId) return;      // ignore other fingers
        drag.x = e.clientX; drag.y = e.clientY;
        if (!drag.moved && Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) > DRAG_THRESH) {
            cancelHold();
            drag.moved = true; document.body.classList.add('rack-dragging');
            // Resolve the scroll container NOW (not at mount): on first
            // mount the rack can be empty/short, so findScrollParent would
            // wrongly fall back to the document and edge-scroll would
            // no-op. By drag time the content is laid out.
            scrollEl = findScrollParent(root);
            rubber = mk('path', { class: 'rubber' }); svg.appendChild(rubber);
            // Cache the (fixed) source anchor + scale once — see updateRubber.
            // The scale can't change mid-drag, so reading it per frame would
            // only thrash layout.
            drag.scale = rootScale();
            drag.anchor = anchor(drag.from + ':' + drag.dir, dkeyGroupMap(), originRect(), drag.scale);
            drag.over = null;
            root.querySelectorAll('.jack.' + opp(drag.dir)).forEach(t => t.classList.add('target-hint'));
            startEdgeScroll();
        }
        if (drag.moved) {
            updateRubber();
            // Only touch the DOM when the hovered target actually changes
            // (querySelectorAll on every move was extra per-move cost).
            const t = document.elementFromPoint(e.clientX, e.clientY);
            const tj = (t && t.closest && t.closest('.jack.' + opp(drag.dir))) || null;
            if (tj !== drag.over) {
                if (drag.over) drag.over.classList.remove('drag-over');
                if (tj) tj.classList.add('drag-over');
                drag.over = tj;
            }
        }
    };

    const onPointerUp = (e) => {
        if (drag && e.pointerId !== drag.pointerId) return;   // a different finger lifted
        if (unitHold) { clearTimeout(unitHold.timer); if (unitHold.fired) { suppressClick = true; armClickSwallow(); } unitHold = null; }
        if (endHold()) { drag = null; return; }
        if (!drag) { if (armed && !(e.target.closest && e.target.closest('.jack'))) setArmed(null); return; }
        const d = drag; drag = null;
        document.body.classList.remove('rack-dragging');
        if (rubber) { rubber.remove(); rubber = null; emitDrag(null, true); }
        root.querySelectorAll('.jack.drag-over').forEach(x => x.classList.remove('drag-over'));
        if (!d.moved) {                                  // tap on a jack
            const jel = root.querySelector(`[data-jack="${cssEsc(d.from + ':' + d.dir)}"]`);
            if (armed && armed.dir !== d.dir) {           // counterpart tapped → patch
                patchByDir(armed.key + ':' + armed.dir, armed.dir, d.from + ':' + d.dir, d.dir);
                setArmed(null); stickyKey = null;
            } else if (armed && armed.key === d.from && armed.dir === d.dir) {
                setArmed(null); stickyKey = null; if (jel) peekJack(jel, false);
            } else {
                setArmed({ key: d.from, dir: d.dir });
                if (jel) { stickyKey = jackKey(jel); peekJack(jel, true, false, true); }
            }
            return;
        }
        const t = document.elementFromPoint(e.clientX, e.clientY);     // drag-drop
        const tj = t && t.closest && t.closest('.jack.' + opp(d.dir));
        if (tj && tj.dataset.jack) {
            const parts = tj.dataset.jack.split(':'); const tdir = parts.pop();
            patchByDir(d.from + ':' + d.dir, d.dir, parts.join(':') + ':' + tdir, tdir);
        }
        setArmed(armed);
    };

    // Pointer cancelled (OS/browser stole the gesture). Tear the drag
    // down cleanly rather than leaving a frozen rubber-band on screen.
    const onPointerCancel = () => {
        // The OS cancels the touch when ITS long-press fires (the haptic
        // the user feels). If a device long-press was pending and hadn't
        // moved, that cancel IS the long-press — open the menu instead of
        // dropping it. But a touch-scroll also cancels the pointer, often
        // before the finger crosses HOLD_MOVE_TOL (the browser commits to
        // scrolling within a frame or two). Distinguish the two by press
        // duration: a genuine hold has been down a while; a scroll-takeover
        // fires almost immediately. Below the threshold → it's a scroll.
        if (unitHold && !unitHold.fired && unitHold.dev
                && performance.now() - unitHold.downT >= UNIT_HOLD_MIN_MS) {
            unitHold.fired = true; hideHoldRing(); suppressClick = true; armClickSwallow(); armCtxGuard();
            openDeviceMenu(unitHold.dev, unitHold.x, unitHold.y);
        }
        cancelUnitHold(); cancelHold();
        if (drag) {
            drag = null;
            document.body.classList.remove('rack-dragging');
            if (rubber) { rubber.remove(); rubber = null; emitDrag(null, true); }
            root.querySelectorAll('.jack.drag-over').forEach(x => x.classList.remove('drag-over'));
            setArmed(armed);
        }
    };

    const onClick = (e) => {
        if (!inRack(e)) return;
        if (suppressClick) { suppressClick = false; return; }
        if (!e.target.isConnected) return;
        // .g-collapse (the panel's left cluster) handles its own toggle;
        // everywhere else on a panel a cable may cross, so fall through
        // to the cable hit-test rather than swallowing the click.
        if (e.target.closest('.jack') || e.target.closest('.g-collapse') || e.target.closest('.fdot')) return;
        const c = cableAtPoint(e.clientX, e.clientY);
        if (c) { e.stopPropagation(); openCableMenu(c, e.clientX, e.clientY); }
    };
    const onContextMenu = (e) => {
        if (!inRack(e)) return;
        const u = e.target.closest('.unit');
        if (u && !inEarZone(u, e.clientX)) { e.preventDefault(); cancelUnitHold(); const dev = deviceForUnit(u); if (dev) openDeviceMenu(dev, e.clientX, e.clientY); }
        else if (e.target.closest('.jack')) e.preventDefault();
    };
    const onMouseOver = (e) => { if (stickyKey || !inRack(e)) return; const j = e.target.closest('.jack'); if (j && j.dataset.jack) peekJack(j, true); };
    const onMouseOut = (e) => { if (stickyKey) return; const j = e.target.closest('.jack'); if (j && j.dataset.jack && (!hold || !hold.active)) peekJack(j, false); };

    // Redraw on viewport resize / orientation change (jack positions
    // move). rAF-coalesced so a burst of resize events costs one redraw.
    let resizePending = false;
    const onResize = () => {
        if (resizePending) return;
        resizePending = true;
        requestAnimationFrame(() => { resizePending = false; drawCables(); });
    };

    // ---- lifecycle ---------------------------------------------------
    engine.mount = ({ rootEl, svgEl }) => {
        root = rootEl; svg = svgEl;
        scrollEl = findScrollParent(rootEl);
        addEventListener('resize', onResize);
        document.addEventListener('pointerdown', onPointerDown);
        document.addEventListener('pointermove', onPointerMove);
        document.addEventListener('pointerup', onPointerUp);
        document.addEventListener('pointercancel', onPointerCancel);
        document.addEventListener('click', onClickCapture, true);   // capture: swallow the long-press lift-click
        document.addEventListener('contextmenu', onContextMenuCapture, true);   // capture: keep native long-press from closing our menu
        document.addEventListener('click', onClick);
        document.addEventListener('contextmenu', onContextMenu);
        document.addEventListener('mouseover', onMouseOver);
        document.addEventListener('mouseout', onMouseOut);
    };
    engine.drawCables = drawCables;
    engine.updateActivity = updateActivity;
    // Spectator hooks. Source sets onPeek to a broadcaster; a watcher
    // calls applyRemotePeek with each incoming key to reproduce the
    // source's peek/spread on its own (locally-drawn) cables.
    engine.onPeek = null;
    engine.applyRemotePeek = (key) => {
        if (!svg || !root) return;
        const want = key || null;
        if ((peekKey || null) === want) return;
        remoteApplying = true;
        try {
            if (want) { const el = jackForKey(want); if (el) peekJackImpl(el, true, true, true); }
            else if (peekKey) { const el = jackForKey(peekKey); if (el) peekJackImpl(el, false); }
        } finally { remoteApplying = false; }
    };
    engine.onDrag = null;
    engine.applyRemoteDrag = (st) => {
        if (!svg || !root) return;
        if (!st || !st.from) {
            if (remoteRubber) { remoteRubber.remove(); remoteRubber = null; }
            return;
        }
        const a = anchor(st.from, dkeyGroupMap());
        if (!a) { if (remoteRubber) { remoteRubber.remove(); remoteRubber = null; } return; }
        // Map the source's fractional endpoint into our own content box.
        const x = (st.fx || 0) * (root.scrollWidth || 1);
        const y = (st.fy || 0) * (root.scrollHeight || 1);
        if (!remoteRubber) { remoteRubber = mk('path', { class: 'rubber' }); svg.appendChild(remoteRubber); }
        remoteRubber.setAttribute('d',
            `M ${a.x} ${a.y} C ${a.x} ${a.y + 40}, ${x} ${y + 40}, ${x} ${y}`);
    };
    engine.destroy = () => {
        removeEventListener('resize', onResize);
        document.removeEventListener('pointerdown', onPointerDown);
        document.removeEventListener('pointermove', onPointerMove);
        document.removeEventListener('pointerup', onPointerUp);
        document.removeEventListener('pointercancel', onPointerCancel);
        document.removeEventListener('click', onClickCapture, true);
        document.removeEventListener('contextmenu', onContextMenuCapture, true);
        document.removeEventListener('click', onClick);
        document.removeEventListener('contextmenu', onContextMenu);
        document.removeEventListener('mouseover', onMouseOver);
        document.removeEventListener('mouseout', onMouseOut);
        document.body.classList.remove('rack-dragging');
        hideHoldRing(); if (holdRing) { holdRing.remove(); holdRing = null; }
    };
    return engine;
}

function findScrollParent(el) {
    if (!el) return document.scrollingElement || document.documentElement;
    let n = el.parentElement;
    while (n) {
        const o = getComputedStyle(n).overflowY;
        if ((o === 'auto' || o === 'scroll') && n.scrollHeight > n.clientHeight) return n;
        n = n.parentElement;
    }
    return document.scrollingElement || document.documentElement;
}
