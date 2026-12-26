/* Solar setup wizard in three steps: your home, your roofs, your solar day.
   What a household rarely knows is estimated, shown as an estimate and can be
   changed later. All data goes to the local wizard process only. */
"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const R = 6378137;
  const lang = (navigator.language || "nl").startsWith("nl") ? "nl" : "en";
  const T = window.STRINGS[lang];
  const token = location.hash.slice(1);
  // Opened from the settings page of `habiwise.serve`: leaving returns there.
  const MOUNTED = location.pathname.startsWith("/setup/");
  const ROOF = "3DBAG roof surface";
  const PANEL_WP = 400;
  const UNKNOWN_RATING = "unknown; set to total panel capacity";
  const state = {
    context: null, screen: "home", trail: [], view: null,
    arrays: [], inverters: [], base: null, current: null,
    faces: null, parcel: [], removed: new Map(), pressed: null, fresh: null, motion: "", wp: "", photoFailed: false, roofsFailed: false, saving: false, retrySave: false, problem: "", summer: null, laid: 0, moved: false, lost: "", roofSpan: 0, day: "today", preview: null, message: "",
  };

  /* ---------- helpers ---------- */
  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (key === "on") for (const [name, fn] of Object.entries(value)) node.addEventListener(name, fn);
      else if (key in node && key !== "list") node[key] = value;
      else node.setAttribute(key, value);
    }
    node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }
  function s(tag, attributes, text) {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const number = (value) => {
    const parsed = Number(String(value).replace(",", "."));
    return String(value).trim() !== "" && Number.isFinite(parsed) ? parsed : null;
  };
  const fixed = (value, digits = 0) => value.toLocaleString(lang, { maximumFractionDigits: digits });
  const fill = (text, values) => text.replace(/\{(\w)\}/g, (_, key) => values[key]);
  const sector = (deg) => Math.round(deg / 45) % 8;
  const heading = (title, text) => [h("h1", {}, title), text ? h("p", { className: "secondary" }, text) : null];
  const list = (...rows) => h("div", { className: "list" }, ...rows);
  const row = (label, value, click) => {
    const text = typeof label === "string" ? h("span", {}, label) : label;
    return click
      ? h("button", { type: "button", className: value === null ? "row disclose" : "row", on: { click } },
        text, value === null ? null : h("span", { className: "value" }, value))
      : h("div", { className: "row" }, text, h("span", { className: "value" }, value));
  };
  const textRow = (label, value, change, props) => h("label", { className: "row" }, h("span", {}, label),
    h("input", { value, ...props, on: { input: (e) => change(e.target.value) } }));
  const numeric = (placeholder) => ({ type: "number", inputMode: "numeric", min: 1, placeholder });

  async function api(path, body) {
    const response = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { "X-Habiwise-Token": token, ...(body && { "Content-Type": "application/json" }) },
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout?.(30000),
    }).catch(() => { throw Object.assign(new Error("offline"), { code: "offline" }); });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw Object.assign(new Error(error.message || response.statusText), { code: error.error });
    }
    return (response.headers.get("Content-Type") || "").startsWith("image/")
      ? response.blob() : response.json();
  }
  function say(message) {
    state.message = message;
    $("message").textContent = message;
  }
  const fail = (error) => say(T[["token", "offline"].includes(error.code) ? error.code : "failed"]);

  /* ---------- roofs in words ---------- */
  const slopeOf = (tilt) => (tilt >= 75 ? "upright" : tilt > 50 ? "steep" : tilt >= 25 ? "normal" : "gentle");
  function describe(a) {
    if (!a.azimuth || !a.tilt) return T.add;
    const d = T.towards[sector(a.azimuth.value)];
    if (a.type === "flat") return fill(T.flatText, { d });
    if (a.type === "vertical") return fill(T.wallText, { d });
    return `${T.side[sector(a.azimuth.value)]}, ${T.slope[slopeOf(a.tilt.value)]}`;
  }
  function nameOf(array) {
    if (array.named) return array.name.trim() || array.id;
    if (!array.azimuth) return T.add;
    const same = state.arrays.filter((a) => !a.named && a.azimuth && describe(a) === describe(array));
    return same.length > 1 ? `${describe(array)} (${same.indexOf(array) + 1})` : describe(array);
  }

  /* ---------- values and where they come from ---------- */
  function newArray() {
    let index = 1;
    while (state.arrays.some((a) => a.id === `array-${index}`)) index += 1;
    return { id: `array-${index}`, name: "", named: false, inverter: state.inverters[0].id,
      type: "pitched", azimuth: null, tilt: null, panels: "", counted: false, wp: "", total: "",
      capacity: null, shade: "unknown", face: null, ref: null };
  }
  const wpOf = (a) => number(a.wp) || number(state.wp);
  function capacityOf(array) {
    const panels = number(array.panels);
    let built = null;
    if (array.total === "" && panels > 0) {
      const wp = wpOf(array) || PANEL_WP;
      built = { value: panels * wp, basis: `${panels} x ${wp} Wp`,
        // Confirmed only when the household gave both the count and the power.
        source: array.counted && wpOf(array) ? "confirmed" : "estimated" };
    } else if (number(array.total) > 0) built = { value: number(array.total), source: "confirmed" };
    if (!built) return null;
    // An untouched value from the file keeps its recorded source.
    const old = array.capacity;
    return old && old.value === built.value && (old.basis || "") === (built.basis || old.basis || "") ? old : built;
  }
  const complete = (a) => Boolean(a.azimuth && a.tilt && capacityOf(a));
  const wpOn = (id) => state.arrays.filter((a) => a.inverter === id)
    .reduce((sum, a) => sum + (capacityOf(a)?.value || 0), 0);
  const usedInverters = () => state.inverters.filter((i) => state.arrays.some((a) => a.inverter === i.id));
  function ratingOf(inverter) {
    const value = number(inverter.ac);
    if (!(value > 0))
      return { value: wpOn(inverter.id), source: "estimated", basis: UNKNOWN_RATING };
    return inverter.rating?.value === value ? inverter.rating : { value, source: "confirmed" };
  }
  function draft() {
    const mounting = { pitched: "close_mount", integrated: "insulated_back", flat: "open_rack", vertical: "open_rack" };
    return {
      inverters: usedInverters().map((i) => ({ id: i.id, ac_rating_w: ratingOf(i) })),
      arrays: state.arrays.map((a) => ({
        id: a.id, name: nameOf(a), inverter: a.inverter, mounting: mounting[a.type],
        capacity_wp: capacityOf(a), azimuth_deg: a.azimuth, tilt_deg: a.tilt, shade: a.shade, roof_ref: a.ref,
      })),
    };
  }

  /* ---------- map ---------- */
  const merc = (lat, lon) => [R * lon * Math.PI / 180, R * Math.asinh(Math.tan(lat * Math.PI / 180))];
  const unmerc = (x, y) => [Math.atan(Math.sinh(y / R)) * 180 / Math.PI, x / R * 180 / Math.PI];
  const imagery = () => Boolean(state.context?.imagery && state.view);
  function extent() {
    const { lat, lon, span } = state.view;
    const [cx, cy] = merc(lat, lon);
    const size = span / Math.cos(lat * Math.PI / 180);
    return { left: cx - size / 2, top: cy + size / 2, size };
  }
  function toPixel([lat, lon]) {
    const e = extent();
    const [x, y] = merc(lat, lon);
    return [(x - e.left) / e.size * 1024, (e.top - y) / e.size * 1024];
  }
  /* Photo and overlay are one square as long as the frame's longest side,
     centred on it, so one scale applies to both axes. */
  function frame() {
    const box = $("frame").getBoundingClientRect();
    const long = Math.max(box.width, box.height);
    return { box, long, scale: long / 1024 };
  }
  function toImage(event) {
    const { box, scale } = frame();
    return [512 + (event.clientX - box.left - box.width / 2) / scale,
      512 + (event.clientY - box.top - box.height / 2) / scale];
  }
  const geoOf = ([px, py]) => {
    const e = extent();
    return unmerc(e.left + px / 1024 * e.size, e.top - py / 1024 * e.size);
  };
  /* Ground metres east and north of the first corner of an outline. */
  function ground(outline) {
    const k = Math.cos(outline[0][0] * Math.PI / 180);
    const [x0, y0] = merc(...outline[0]);
    return outline.map(([lat, lon]) => {
      const [x, y] = merc(lat, lon);
      return [(x - x0) * k, (y - y0) * k];
    });
  }
  function area(outline) {
    const points = ground(outline);
    return Math.abs(points.reduce((sum, [x, y], i) => {
      const [x2, y2] = points[(i + 1) % points.length];
      return sum + x * y2 - x2 * y;
    }, 0)) / 2;
  }
  const within = ([x, y], polygon) => polygon.reduce((inside, [x1, y1], i) => {
    const [x2, y2] = polygon[(i + 1) % polygon.length];
    return (y1 > y) !== (y2 > y) && x < x1 + (y - y1) / (y2 - y1) * (x2 - x1) ? !inside : inside;
  }, false);
  const centreOf = (points) => points.reduce((a, p) => [a[0] + p[0] / points.length, a[1] + p[1] / points.length], [0, 0]);
  /* A street or a whole estate is not a plot that helps anyone find home. */
  function plotSize() {
    if (!state.parcel.length) return null;
    const points = ground(state.parcel);
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const size = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
    return size <= 100 ? size : null;
  }
  /* The faces on the household's own plot; all of them when the plot is unknown. */
  function ownFaces() {
    const all = state.faces || [];
    if (!state.parcel.length) return all;
    const own = all.filter((face) => within(centreOf(face.outline), state.parcel));
    return own.length ? own : all;
  }
  const arrayOfFace = (face) => state.arrays.find((a) => a.face === face.id);
  /* Saved with a roof, so the same face is recognised on reopening. A mark of
     its outline (FNV-1a), not an address or a position. */
  const refOf = (face) => [...JSON.stringify(face.outline)]
    .reduce((hash, c) => Math.imul(hash ^ c.charCodeAt(0), 16777619) >>> 0, 2166136261)
    .toString(16).padStart(8, "0");
  const faceOfArray = (array) => (state.faces || []).find((f) => f.id === array.face);
  const layouts = new Map();
  function panelsOn(array, scale = 1) {
    const face = faceOfArray(array);
    if (!face || !array.azimuth || !array.tilt) return null;
    const key = `${face.id}|${array.azimuth.value}|${array.tilt.value}|${scale}`;
    if (!layouts.has(key)) {
      const k = Math.cos(face.outline[0][0] * Math.PI / 180);
      const [x0, y0] = merc(...face.outline[0]);
      layouts.set(key, window.PANELS.layout(ground(face.outline), array.azimuth.value, array.tilt.value, scale)
        .map((panel) => panel.map(([e, n]) => unmerc(x0 + e / k, y0 + n / k))));
    }
    return layouts.get(key);
  }

  /* The camera (`state.view`) moves freely; photos are fetched for where it is
     heading and laid over their own ground until then, so nothing jumps. */
  const MIN_SPAN = 15;
  const MAX_SPAN = 200;
  const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  /* As many as were entered, smaller when the face seems too small for them:
     the picture never shows another number than the words do. */
  function drawnOn(array) {
    const count = Math.floor(number(array.panels) || 0);
    for (const scale of [1, 0.85, 0.7, 0.55, 0.4, 0.3, 0.2]) {
      const panels = panelsOn(array, scale);
      if (!panels) return [];
      if (panels.length >= count) return panels.slice(0, count);
    }
    return [];
  }

  let photoKey = "";
  async function loadPhoto(view = state.view) {
    const spans = state.context.spans;
    const span = spans.find((value) => value >= view.span * 1.1) || spans[spans.length - 1];
    const lat = view.lat.toFixed(7);
    const lon = view.lon.toFixed(7);
    const key = `${lat},${lon},${span}`;
    if (key === photoKey) return;
    photoKey = key;
    state.photoFailed = false;
    mapState();
    try {
      const blob = await api(`api/imagery?lat=${lat}&lon=${lon}&span=${span}`);
      if (key !== photoKey) return;
      const url = URL.createObjectURL(blob);
      const probe = new Image();
      probe.src = url;
      await probe.decode();
      if (key !== photoKey) return URL.revokeObjectURL(url);
      const [under, photo] = [$("under"), $("photo")];
      if (photo.geo) {
        URL.revokeObjectURL(under.src);
        under.src = photo.src;
        under.geo = photo.geo;
      }
      const [x, y] = merc(Number(lat), Number(lon));
      photo.src = url;
      photo.geo = { x, y, size: span / Math.cos(Number(lat) * Math.PI / 180) };
      photo.classList.remove("arrive");
      void photo.offsetWidth;
      photo.classList.add("arrive");
      applyCamera();
      mapState();
      if (state.screen === "home") render();
    } catch (error) {
      if (key !== photoKey) return;
      photoKey = "";
      state.photoFailed = true;
      // Go back to what the last photo does cover, rather than showing a gap.
      const last = $("photo").geo;
      if (last) {
        halt();
        const [lat, lon] = unmerc(last.x, last.y);
        Object.assign(state.view, { lat, lon, span: last.size * Math.cos(lat * Math.PI / 180) / 1.1 });
        applyCamera();
      }
      mapState();
      if (state.screen === "home") render();
    }
  }
  /* What the map is waiting for, or why it is empty. */
  function mapState() {
    const failed = state.photoFailed;
    $("mapstate").hidden = Boolean($("photo").geo) && (!failed || Boolean(state.lost));
    $("frame").classList.toggle("waiting", !failed && !$("photo").geo);
    $("mapstate").classList.toggle("failed", failed);
    $("mapstate-text").textContent = failed ? T.noPhoto : T.loadingMap;
    $("mapstate-retry").textContent = T.retry;
    $("mapstate-retry").hidden = !failed;
  }
  function applyCamera() {
    if (!state.view || $("map").hidden) return;
    const { box, long } = frame();
    const e = extent();
    const [cx, cy] = [e.left + e.size / 2, e.top - e.size / 2];
    for (const layer of [$("under"), $("photo"), $("overlay")]) {
      Object.assign(layer.style, { width: `${long}px`, height: `${long}px`,
        left: `${(box.width - long) / 2}px`, top: `${(box.height - long) / 2}px` });
      const geo = layer.geo;
      if (geo) layer.style.transform = `translate(${(geo.x - cx) / e.size * long}px, ${(cy - geo.y) / e.size * long}px) scale(${geo.size / e.size})`;
    }
    drawMap();
  }
  let flight = 0;
  function halt() {
    cancelAnimationFrame(flight);
    flight = 0;
  }
  /* One eased movement from where the camera is to where it should be. */
  function moveTo(target, animate = true) {
    halt();
    const from = { ...state.view };
    loadPhoto(target);
    if (!animate || still() || !$("photo").geo) {
      Object.assign(state.view, target);
      return applyCamera();
    }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, Math.max(0, (now - start) / 700));
      const k = t < 0.5 ? 4 * t * t * t : 1 - (2 - 2 * t) ** 3 / 2;
      Object.assign(state.view, { lat: from.lat + (target.lat - from.lat) * k,
        lon: from.lon + (target.lon - from.lon) * k, span: from.span * (target.span / from.span) ** k });
      applyCamera();
      flight = t < 1 ? requestAnimationFrame(step) : 0;
    };
    flight = requestAnimationFrame(step);
  }
  /* The view that centres these positions, as close as leaves them some air. */
  function viewOf(positions, air, box = frame().box) {
    const points = positions.map((p) => merc(...p));
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const [lat, lon] = unmerc((Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2);
    const long = Math.max(box.width, box.height) || 1;
    const size = Math.max((Math.max(...xs) - Math.min(...xs)) * long / (box.width || long),
      (Math.max(...ys) - Math.min(...ys)) * long / (box.height || long)) * Math.cos(lat * Math.PI / 180) * air;
    return { lat, lon, span: Math.min(MAX_SPAN, Math.max(MIN_SPAN, size)) };
  }
  let parcelRun = 0;
  function loadParcel() {
    const run = ++parcelRun;
    const { lat, lon } = state.view;
    state.anchor = { lat, lon };
    // The outline only helps to recognise the home; the flow works without it.
    api(`api/parcel?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}`)
      .then((result) => {
        if (run !== parcelRun) return;
        state.parcel = result.outline;
        render();
        loadArea();
      }).catch(() => { if (run === parcelRun) { state.parcel = []; loadArea(); } });
  }
  let areaRun = 0;
  let areaPending = false;
  async function loadArea() {
    areaPending = true;
    const run = ++areaRun;
    const { lat, lon } = state.anchor || state.view;
    state.faces = null;
    state.roofsFailed = false;
    // An enrichment: the roof can also be added by hand when this is unavailable.
    const result = await api(`api/roofs?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}`)
      .catch(() => null);
    if (run !== areaRun) return;
    areaPending = false;
    if (!result) {
      state.faces = [];
      state.roofsFailed = true;
      return render();
    }
    // Gutters and dormer cheeks would only add noise to the choice.
    state.faces = result.surfaces.filter((f) => area(f.outline) >= 6);
    layouts.clear();
    spots.clear();
    // Reopened from the file: find the faces its values were taken from.
    for (const array of state.arrays) {
      if (array.face) continue;
      const same = array.ref && state.faces.find((f) => !arrayOfFace(f) && refOf(f) === array.ref);
      if (same) array.face = same.id;
      if (same || array.azimuth?.basis !== ROOF) continue;
      array.face = state.faces.find((f) => f.azimuth_deg !== null && !arrayOfFace(f)
        && Math.round(f.azimuth_deg * 10) / 10 % 360 === array.azimuth.value
        && (array.tilt.basis !== ROOF || Math.round(f.tilt_deg) === array.tilt.value))?.id || null;
    }
    // On the first step a dragged map stays where it was put.
    if (state.screen !== "home") framed = "";
    // Without a building to show, the plot is the next best thing to fly to.
    else if (!framed && plotSize() && !houseFaces().length) {
      framed = "home";
      moveTo(viewOf(state.parcel, 1.15));
    }
    render();
  }
  /* The building at the address, or the largest one on the plot. */
  function houseFaces() {
    if (!plotSize()) return [];
    const own = ownFaces().filter((f) => within(centreOf(f.outline), state.parcel));
    const part = (f) => f.id.replace(/-\d+$/, "");
    const at = state.anchor && own.find((f) => within([state.anchor.lat, state.anchor.lon], f.outline));
    const sizes = new Map();
    for (const f of own) sizes.set(part(f), (sizes.get(part(f)) || 0) + area(f.outline));
    const house = at ? part(at) : [...sizes].sort((a, b) => b[1] - a[1])[0]?.[0];
    return own.filter((f) => part(f) === house);
  }
  /* Come closer once per screen, so dragging afterwards is respected. */
  let framed = "";
  function frameRoofs() {
    if (!plotSize()) return;
    const faces = state.screen === "home" ? houseFaces() : state.screen === "faces" ? ownFaces()
      : ["review", "saved"].includes(state.screen) ? state.arrays.map(faceOfArray).filter(Boolean) : [];
    if (!faces.length || framed === state.screen) return;
    framed = state.screen;
    const { box } = frame();
    // A small map has no room to spare around the house.
    const air = (state.screen === "home" ? 1.9 : 1.5) * (box.height < 260 ? 0.75 : 1);
    const target = viewOf(faces.flatMap((f) => f.outline), air);
    if (state.screen === "faces") state.roofSpan = target.span;
    moveTo(target);
  }

  /* A chosen roof lights up with its panels; a free one only carries a small
     plus, so the photo stays calm. Lines appear only under a finger. */
  function drawRoofs(svg, points) {
    const fresh = state.fresh && performance.now() - state.fresh.at < 400 ? state.fresh : null;
    const arriving = (node, id) => {
      if (fresh?.id !== id || still()) return node;
      node.classList.add("arrive");
      node.style.animationDelay = `${fresh.at - performance.now()}ms`;
      return node;
    };
    const free = [];
    for (const face of ownFaces()) {
      const owner = arrayOfFace(face);
      if (owner) svg.append(arriving(s("polygon", { class: "face chosen", points: points(face.outline) }), face.id));
      else if (state.screen === "faces") {
        free.push(face);
        if (state.pressed === face.id) svg.append(s("polygon", { class: "face pressed", points: points(face.outline) }));
      }
    }
    let laid = 0;
    for (const array of state.arrays) {
      for (const panel of drawnOn(array)) {
        const node = arriving(s("polygon", { class: "panel-shape", points: points(panel) }), array.face);
        // Saved: the panels are laid on the roof, one after the other.
        if (state.screen === "saved" && state.laid && !still()) {
          node.classList.add("arrive");
          node.style.animationDelay = `${state.laid + 250 + 90 * laid++ - performance.now()}ms`;
        }
        svg.append(node);
      }
    }
    // Largest first; a plus that would crowd another is left out.
    const unit = 1 / frame().scale;
    const placed = [];
    for (const face of free.sort((a, b) => area(b.outline) - area(a.outline))) {
      const spot = spotOn(face);
      if (!spot) continue;
      const [x, y] = toPixel(spot);
      if (placed.some(([px, py]) => Math.hypot(px - x, py - y) < 44 * unit)) continue;
      placed.push([x, y]);
      const plus = s("g", { class: "plus", transform: `translate(${x} ${y}) scale(${unit})` });
      plus.append(s("circle", { r: 13 }), s("path", { d: "M-6 0 H6 M0 -6 V6" }));
      svg.append(plus);
    }
  }
  const spots = new Map();
  /* A position well inside a face that could hold a few panels. */
  function spotOn(face) {
    if (!spots.has(face.id)) {
      const k = Math.cos(face.outline[0][0] * Math.PI / 180);
      const [x0, y0] = merc(...face.outline[0]);
      const fits = window.PANELS.layout(ground(face.outline), face.azimuth_deg ?? 180, face.tilt_deg);
      spots.set(face.id, fits.length < 2 ? null : unmerc(
        x0 + fits[0].reduce((a, p) => a + p[0] / 4, 0) / k, y0 + fits[0].reduce((a, p) => a + p[1] / 4, 0) / k));
    }
    return spots.get(face.id);
  }

  function drawMap() {
    const svg = $("overlay");
    svg.replaceChildren();
    if (!state.view || $("map").hidden) return;
    const points = (outline) => outline.map((p) => toPixel(p).join(",")).join(" ");
    // Only the home stays in full light: the house first, then all its roofs.
    const lit = state.screen === "home" ? houseFaces() : plotSize() && state.screen !== "direction" ? ownFaces() : [];
    if (lit.length) {
      const all = { x: -4000, y: -4000, width: 9000, height: 9000 };
      const mask = s("mask", { id: "house", maskUnits: "userSpaceOnUse", ...all });
      mask.append(s("rect", { ...all, fill: "#fff" }));
      for (const face of lit) mask.append(s("polygon", { points: points(face.outline), fill: "#000", stroke: "#000", "stroke-width": 3 }));
      svg.append(mask, s("rect", { class: "dim house", ...all, mask: "url(#house)" }));
      if (state.screen === "home") svg.append(s("polygon", { class: "parcel", points: points(state.parcel) }));
    } else if (plotSize()) {
      // Everything outside the plot steps back, so the home stands out.
      const ring = state.parcel.map((p) => toPixel(p).join(" ")).join(" L ");
      svg.append(s("path", { class: "dim", "fill-rule": "evenodd", d: `M -4000 -4000 H 5000 V 5000 H -4000 Z M ${ring} Z` }));
      svg.append(s("polygon", { class: "parcel", points: points(state.parcel) }));
    } else if (state.screen === "home") svg.append(s("circle", { class: "pin", cx: 512, cy: 512, r: 14 }));
    if (["faces", "review", "saved"].includes(state.screen)) drawRoofs(svg, points);
    if (state.screen === "direction" && state.current) {
      const face = faceOfArray(state.current);
      if (face) svg.append(s("polygon", { class: "face chosen", points: points(face.outline) }));
      if (state.current.azimuth) {
        const [x, y] = face ? centreOf(face.outline.map(toPixel)) : [512, 512];
        const g = s("g", { transform: `translate(${x} ${y}) rotate(${state.current.azimuth.value})` });
        g.append(s("path", { class: "beam", d: "M0 -120 L38 -52 L14 -62 L14 40 L-14 40 L-14 -62 L-38 -52 Z" }));
        svg.append(g);
      }
    }
  }

  const pointers = new Map();
  let gesture = null;
  /* The middle of the fingers, in image pixels, and how far apart they are. */
  function grip() {
    const all = [...pointers.values()].map(toImage);
    const middle = [0, 1].map((i) => all.reduce((sum, p) => sum + p[i] / all.length, 0));
    return { middle, spread: all.length > 1 ? Math.hypot(all[0][0] - all[1][0], all[0][1] - all[1][1]) : 0 };
  }
  /* Keep the ground that was under `from` under `to`, at this span. */
  function place(view, from, to, span) {
    const size = view.span / Math.cos(view.lat * Math.PI / 180);
    const [cx, cy] = merc(view.lat, view.lon);
    const ground = [cx + (from[0] - 512) / 1024 * size, cy - (from[1] - 512) / 1024 * size];
    // While choosing roofs, not so far out that they are too small to hit.
    const most = state.screen === "faces" && state.roofSpan ? Math.min(MAX_SPAN, state.roofSpan * 1.5) : MAX_SPAN;
    const next = Math.min(Math.max(most, view.span), Math.max(MIN_SPAN, span));
    const wide = next / Math.cos(view.lat * Math.PI / 180);
    const [lat, lon] = unmerc(ground[0] - (to[0] - 512) / 1024 * wide, ground[1] + (to[1] - 512) / 1024 * wide);
    Object.assign(state.view, { lat, lon, span: next });
    applyCamera();
  }
  const regrip = () => Object.assign(gesture, { from: grip(), view: { ...state.view } });
  const movable = () => imagery() && !["review", "saved"].includes(state.screen);
  function press(id) {
    if (state.pressed === id) return;
    state.pressed = id;
    drawMap();
  }
  $("frame").addEventListener("pointerdown", (event) => {
    if (!movable() || event.target.closest("a, button")) return;
    halt();
    $("frame").setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, event);
    if (pointers.size === 1) {
      gesture = { moved: false, many: false };
      regrip();
      // The roof under the finger answers before it is let go.
      if (state.screen === "faces") press(faceAt(geoOf(toImage(event)))?.id || null);
    } else {
      gesture.moved = gesture.many = true;
      regrip();
      press(null);
    }
  });
  $("frame").addEventListener("pointermove", (event) => {
    if (!gesture || !pointers.has(event.pointerId)) return;
    pointers.set(event.pointerId, event);
    const now = grip();
    const travel = Math.hypot(now.middle[0] - gesture.from.middle[0], now.middle[1] - gesture.from.middle[1]);
    if (!gesture.moved && travel * frame().scale <= 8) return;
    gesture.moved = true;
    state.pressed = null;
    const zoom = gesture.from.spread && now.spread ? now.spread / gesture.from.spread : 1;
    place(gesture.view, gesture.from.middle, now.middle, gesture.view.span / zoom);
  });
  function release(event) {
    if (!gesture || !pointers.delete(event.pointerId)) return;
    if (pointers.size) return regrip();
    const { moved, many } = gesture;
    gesture = null;
    state.pressed = null;
    if (moved) {
      loadPhoto();
      if (state.screen === "home" && !many) {
        state.moved = true;
        loadParcel();
      }
    } else if (state.screen === "faces" && event.type === "pointerup") tapFace(faceAt(geoOf(toImage(event))));
    drawMap();
  }
  $("frame").addEventListener("pointerup", release);
  $("frame").addEventListener("pointercancel", release);
  let settle = 0;
  $("frame").addEventListener("wheel", (event) => {
    if (!movable()) return;
    event.preventDefault();
    halt();
    const at = toImage(event);
    place({ ...state.view }, at, at, state.view.span * Math.exp(event.deltaY * 0.002));
    clearTimeout(settle);
    settle = setTimeout(() => loadPhoto(), 150);
  }, { passive: false });
  $("frame").addEventListener("keydown", (event) => {
    const move = { ArrowLeft: [-96, 0], ArrowRight: [96, 0], ArrowUp: [0, -96], ArrowDown: [0, 96] }[event.key];
    const zoom = { "+": 0.7, "=": 0.7, "-": 1.4 }[event.key];
    if (!movable() || (!move && !zoom)) return;
    event.preventDefault();
    halt();
    const from = [512 + (move?.[0] || 0), 512 + (move?.[1] || 0)];
    place({ ...state.view }, from, [512, 512], state.view.span * (zoom || 1));
    loadPhoto();
    if (state.screen === "home" && move) loadParcel();
  });
  new ResizeObserver(() => applyCamera()).observe($("frame"));

  const NEAR_M = 2.5;
  /* Ground metres from a position to the nearest edge of an outline. */
  function distance(position, outline) {
    const [[px, py], ...points] = ground([position, ...outline]).map(([x, y]) => [x, y]);
    const local = points.map(([x, y]) => [x - px, y - py]);
    return Math.min(...local.map(([x1, y1], i) => {
      const [x2, y2] = local[(i + 1) % local.length];
      const [dx, dy] = [x2 - x1, y2 - y1];
      const t = Math.max(0, Math.min(1, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy || 1)));
      return Math.hypot(x1 + t * dx, y1 + t * dy);
    }));
  }

  /* The smallest face under the finger is the one meant (a dormer on a roof). */
  function faceAt(point) {
    let face = ownFaces().filter((f) => within(point, f.outline))
      .sort((a, b) => area(a.outline) - area(b.outline))[0];
    // The photo leans tall roofs a little, so a tap just beside one still counts.
    // It only ever adds: removing takes a tap on the face itself.
    if (!face) {
      const near = ownFaces().filter((f) => !arrayOfFace(f))
        .map((f) => [distance(point, f.outline), f]).sort((a, b) => a[0] - b[0])[0];
      if (near && near[0] <= NEAR_M) face = near[1];
    }
    return face;
  }

  function tapFace(face) {
    if (!face) return;
    const owner = arrayOfFace(face);
    if (owner) {
      // Kept aside, so that tapping again brings back what was typed.
      state.removed.set(face.id, owner);
      state.arrays = state.arrays.filter((a) => a !== owner);
      return render();
    }
    if (state.arrays.length >= 16) return;
    state.fresh = { id: face.id, at: performance.now() };
    const kept = state.removed.get(face.id);
    if (kept && !state.arrays.some((a) => a.id === kept.id)
      && state.inverters.some((i) => i.id === kept.inverter)) {
      state.arrays.push(kept);
      return render();
    }
    const array = newArray();
    array.face = face.id;
    array.ref = refOf(face);
    const flat = face.tilt_deg < 10;
    array.type = flat ? "flat" : "pitched";
    if (face.azimuth_deg !== null && !flat)
      array.azimuth = { value: Math.round(face.azimuth_deg * 10) / 10 % 360, source: "derived", basis: ROOF };
    // A flat roof says nothing about the rack standing on it.
    array.tilt = flat ? { value: 10, source: "estimated", basis: "flat-roof rack, not measured" }
      : { value: Math.round(face.tilt_deg), source: "derived", basis: ROOF };
    state.arrays.push(array);
    if (!array.azimuth) return go("direction", array);
    render();
  }

  /* ---------- screens ---------- */
  function go(screen, current = state.current) {
    state.trail.push({ screen: state.screen, current: state.current });
    Object.assign(state, { screen, current, message: "", motion: "forward" });
    render();
    $("panel").scrollTop = $("layout").scrollTop = 0;
  }
  function show(previous) {
    Object.assign(state, previous, { message: "", motion: "back" });
    if (state.screen === "review") review();
    else render();
  }
  function back() {
    const previous = state.trail.pop();
    if (!previous) { if (MOUNTED) location.assign("/"); return; }
    // A roof abandoned before its direction is known is dropped.
    if (state.screen === "direction" && state.current && !(state.current.azimuth && state.current.tilt))
      state.arrays = state.arrays.filter((a) => a !== state.current);
    show(previous);
  }
  /* Leave the questions about one roof and return to where they began. */
  function finishRoof() {
    while (state.trail.length) {
      const previous = state.trail.pop();
      if (!["direction", "pitch", "tilt"].includes(previous.screen)) return show(previous);
    }
  }
  function addByHand() {
    const array = newArray();
    state.arrays.push(array);
    go("direction", array);
  }
  let previewRun = 0;
  async function review() {
    const run = ++previewRun;
    state.preview = null;
    state.lost = "";
    state.message = "";
    if (state.photoFailed) loadPhoto();
    if (state.screen !== "review") go("review", null);
    else render();
    try {
      const year = new Date().getFullYear();
      const now = new Date();
      const day = { today: `${year}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
        summer: `${year}-06-21`, winter: `${year}-12-21` }[state.day];
      const result = await api("api/preview", { draft: draft(), date: day });
      if (run !== previewRun) return;
      state.preview = result.preview || false;
      state.lost = "";
      say("");
    } catch (error) {
      if (run !== previewRun) return;
      state.preview = "failed";
      state.lost = error.code === "offline" ? "preview" : "";
      state.message = state.lost ? T.lost : error.code === "token" ? T.token : "";
    }
    render();
  }
  async function save() {
    state.saving = true;
    state.message = "";
    state.lost = "";
    render();
    try {
      const result = await api("api/save", { draft: draft(), base: state.base, confirm: true });
      state.base = result.base;
      state.summer = (await api("api/preview", { draft: draft(), date: `${new Date().getFullYear()}-06-21` })
        .catch(() => ({}))).preview?.total_kwh ?? null;
      state.trail = [];
      state.screen = "saved";
      state.laid = performance.now();
      state.motion = "forward";
      state.retrySave = false;
      forget();
    } catch (error) {
      state.retrySave = true;
      if (error.code === "conflict") {
        // Keep what was entered; saving again is then a deliberate choice.
        state.base = (await api("api/context").catch(() => ({ base: state.base }))).base;
        state.message = T.conflict;
      } else {
        state.lost = error.code === "offline" ? "save" : "";
        state.message = state.lost ? T.lost : error.code === "token" ? T.token : T.saveFailed;
      }
    }
    state.saving = false;
    render();
  }

  function compass(array) {
    const dial = s("svg", { viewBox: "-100 -100 200 200", class: "compass", role: "slider", tabindex: "0",
      "aria-label": T.direction, "aria-valuemin": 0, "aria-valuemax": 359,
      "aria-valuenow": Math.round(array.azimuth?.value ?? 180) });
    dial.append(s("circle", { r: 98, style: "fill: var(--surface)" }));
    const needle = s("g", {});
    T.points.forEach((name, index) => {
      const a = index * Math.PI / 4;
      dial.append(s("text", { x: 78 * Math.sin(a), y: -78 * Math.cos(a) + 6, "text-anchor": "middle",
        style: index % 2 ? "fill: var(--label-3)" : "fill: var(--label)", "font-size": index % 2 ? 13 : 18 }, name));
    });
    needle.append(s("path", { d: "M0 -60 L18 -26 L5 -31 L5 42 L-5 42 L-5 -31 L-18 -26 Z", fill: "#ffb340" }));
    dial.append(needle);
    const readout = h("p", { className: "big centre" });
    const update = () => {
      needle.setAttribute("transform", `rotate(${array.azimuth?.value ?? 180})`);
      needle.setAttribute("opacity", array.azimuth ? 1 : 0.35);
      readout.textContent = array.azimuth ? T.names[sector(array.azimuth.value)] : "\u00a0";
      dial.setAttribute("aria-valuetext", readout.textContent);
      drawMap();
    };
    const set = (value) => {
      array.azimuth = { value: ((value % 360) + 360) % 360, source: "confirmed" };
      say("");
      update();
    };
    const point = (event) => {
      const box = dial.getBoundingClientRect();
      set(Math.round(Math.atan2(event.clientX - box.left - box.width / 2,
        -(event.clientY - box.top - box.height / 2)) * 180 / Math.PI));
    };
    dial.addEventListener("pointerdown", (event) => { dial.setPointerCapture(event.pointerId); point(event); });
    dial.addEventListener("pointermove", (event) => { if (dial.hasPointerCapture(event.pointerId)) point(event); });
    dial.addEventListener("keydown", (event) => {
      const step = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5 }[event.key];
      if (!step) return;
      event.preventDefault();
      set((array.azimuth?.value ?? 180) + step);
    });
    queueMicrotask(update);
    return [readout, dial];
  }

  function chart(preview) {
    const max = Math.max(100, ...preview.total_w);
    const x = (i) => 18 + i / preview.hours.length * 334;
    const y = (w) => 76 - w / max * 70;
    const svg = s("svg", { viewBox: "0 0 360 98", class: "chart", role: "img",
      "aria-label": fill(T.kwh, { v: fixed(preview.total_kwh, 1) }) });
    preview.hours.forEach((hour, i) => {
      if (hour % 6 === 0) svg.append(s("text", { x: x(i), y: 94, "text-anchor": "middle" }, `${hour}:00`));
    });
    // Each value is the mean over its hour, so it sits in the middle of it.
    const pts = preview.total_w.map((w, i) => [x(i + 0.5), y(w)]);
    const curve = Controls.smoothPath(pts);
    svg.append(s("path", { d: `${curve}L${x(preview.hours.length - 0.5)},${y(0)}L${x(0.5)},${y(0)}Z`, class: "sunfill" }));
    svg.append(s("path", { d: curve, fill: "none", class: "sunline", "stroke-width": 2, "stroke-linejoin": "round" }));
    return svg;
  }

  function stepper(array, changed) {
    const where = () => `, ${nameOf(array)}`;
    const input = h("input", { type: "number", inputMode: "numeric", min: 1, value: array.panels, placeholder: "?",
      "aria-label": T.count + where(), on: { input: (e) => set(e.target.value) } });
    const set = (value) => {
      Object.assign(array, { panels: value, counted: true, total: "" });
      say("");
      changed();
    };
    const nudge = (by) => h("button", { type: "button", "aria-label": (by > 0 ? T.morePanels : T.fewerPanels) + where(), on: { click: () => {
      input.value = String(Math.max(1, (number(array.panels) || 0) + by));
      set(input.value);
    } } }, by > 0 ? "+" : "−");
    return h("div", { className: "stepper" }, nudge(-1), input, nudge(1));
  }
  /* One chosen roof on the second step: what it is, and how many panels. */
  function roofRow(array) {
    const note = h("p", { className: "note" });
    const check = () => {
      const fits = panelsOn(array);
      note.textContent = fits && number(array.panels) > fits.length ? T.tooMany : "";
    };
    check();
    // Two calm rows per roof: the name opens its details, the count sits beside its stepper.
    return h("div", { className: "roof" },
      h("button", { type: "button", className: "row disclose", on: { click: () => go("detail", array) } },
        h("span", { className: "grow name" }, nameOf(array))),
      h("div", { className: "row" }, h("span", { className: "grow" }, T.count), stepper(array, () => { check(); drawMap(); })),
      note);
  }

  const panelsText = (a) => (number(a.panels) === 1 ? T.onePanel : fill(T.panels, { n: number(a.panels) }));
  const tag = (text, quantity) => (quantity.source === "estimated" ? `${text} · ${T.estimate}` : text);
  const marked = (label, estimated) => h("span", {}, label,
    estimated ? h("small", {}, T.estimate) : null);

  const busy = (text) => h("p", { className: "busy", role: "status" }, h("i", { "aria-hidden": "true" }), text);

  /* The roofs as buttons: the map is a picture to VoiceOver and the keyboard. */
  function roofButtons() {
    const words = (face) => {
      const flat = face.tilt_deg < 10 || face.azimuth_deg === null;
      return describe({ type: flat ? "flat" : "pitched", azimuth: { value: face.azimuth_deg ?? 180 }, tilt: { value: face.tilt_deg } });
    };
    const faces = ownFaces().filter((face) => arrayOfFace(face) || spotOn(face));
    const names = faces.map(words);
    return h("div", { className: "roofkeys", role: "group", "aria-label": T.roofs }, ...faces.map((face, i) => {
      const twin = names.filter((name) => name === names[i]).length > 1;
      return h("button", { type: "button", "aria-pressed": String(Boolean(arrayOfFace(face))), "data-face": face.id,
        on: { click: () => { tapFace(face); document.querySelector(`[data-face="${face.id}"]`)?.focus(); },
          focus: () => press(face.id), blur: () => press(null) } },
      twin ? `${names[i]} (${names.slice(0, i + 1).filter((name) => name === names[i]).length})` : names[i]);
    }));
  }

  /* Each screen: its content, the one filled button, and at most one link. */
  const screens = {
    home() {
      const map = imagery();
      const confirm = () => {
        go("faces", null);
        if (!map) state.faces = [];
        else if (state.faces === null && !areaPending) loadArea();
        render();
      };
      if (!map) return { content: heading(T.homeNoMap, T.homeNoMapText), primary: [T.start, confirm] };
      if ($("photo").geo) return { content: heading(T.home, T.homeText), primary: [T.homeYes, confirm] };
      if (!state.photoFailed) return { content: heading(T.finding), primary: [T.homeYes, null] };
      // No photo: the address is the honest thing left to confirm, until the map is moved.
      const address = !state.moved && state.context.address;
      return {
        content: heading(address ? T.homeAddress : T.homeUnseen, address || T.homeUnseenText),
        primary: [address ? T.homeAddressYes : T.homeAnyway, confirm],
      };
    },
    faces() {
      const loading = imagery() && state.faces === null;
      const none = !loading && !ownFaces().length;
      const ready = state.arrays.length && state.arrays.every(complete);
      const chosen = state.arrays.length
        ? [h("div", { className: "list" }, ...state.arrays.map(roofRow))] : [];
      const down = state.roofsFailed && !state.arrays.length;
      const retry = () => { loadArea(); render(); };
      const title = down ? T.roofsDown : none && !state.arrays.length ? (imagery() ? T.noFaces : T.faces) : T.faces;
      const counting = state.arrays.some((a) => a.total === "" && !(number(a.panels) > 0));
      // One line under the title at all times, so nothing below it jumps.
      // The building data changed: say so, or the same roof is easily tapped twice.
      const unplaced = state.faces?.length && state.arrays.find((a) => a.ref && !faceOfArray(a));
      const text = loading ? null : down ? T.roofsDownText
        : unplaced ? fill(T.unplaced, { r: nameOf(unplaced) }) : counting ? T.howMany
        : none && !state.arrays.length ? (imagery() ? T.noFacesText : null)
        : state.arrays.some(faceOfArray) ? T.moreText : T.facesText;
      return {
        content: [...heading(title, text), loading ? busy(T.loading) : null, loading || !imagery() ? null : roofButtons(), ...chosen],
        primary: down ? [T.retry, retry] : none && !state.arrays.length ? [T.addOwn, addByHand]
          : [T.next, ready ? review : null],
        link: down ? [T.addOwn, addByHand] : none && !state.arrays.length ? null
          : [none || loading ? T.addOwn : T.missing, addByHand],
      };
    },
    direction() {
      const array = state.current;
      return {
        content: [...heading(T.which, T.whichText), ...compass(array)],
        primary: [T.next, () => {
          if (!array.azimuth) return say(T.needDirection);
          if (array.tilt) return finishRoof();
          go("pitch");
        }],
      };
    },
    pitch() {
      const array = state.current;
      const choose = (type, tilt) => {
        array.type = type;
        array.tilt = { value: tilt, source: "estimated", basis: "mounting-type estimate, not measured" };
        finishRoof();
      };
      return {
        content: [...heading(T.pitch),
          list(row(T.gentle, null, () => choose("pitched", 20)),
            row(T.normal, null, () => choose("pitched", 35)),
            row(T.steep, null, () => choose("pitched", 50)),
            row(T.flatRack, null, () => choose("flat", 10)),
            row(T.upright, null, () => choose("vertical", 90)),
            row(T.exact, null, () => { array.tilt ||= { value: 35, source: "estimated" }; go("tilt"); }))],
      };
    },
    tilt() {
      const array = state.current;
      const readout = h("p", { className: "big centre" }, `${fixed(array.tilt.value)}°`);
      return {
        content: [...heading(T.tilt), readout, h("input", { type: "range", min: 0, max: 90, value: array.tilt.value,
          "aria-label": T.tilt, on: { input: (e) => {
            array.tilt = { value: Number(e.target.value), source: "confirmed" };
            readout.textContent = `${e.target.value}°`;
          } } })],
        primary: [T.done, finishRoof],
      };
    },
    review() {
      const preview = state.preview;
      const days = Controls.segmented({ name: T.day, options: ["today", "summer", "winter"].map((day) => ({ value: day, label: T[day] })),
        value: state.day, onChange: (day) => { state.day = day; review(); } });
      const wp = [...new Set(state.arrays.filter((a) => a.total === "").map((a) => wpOf(a) || PANEL_WP))];
      const given = state.arrays.every((a) => wpOf(a));
      const power = wp.length ? fill(T.watt, { v: wp.map((v) => fixed(v)).join(" / ") }) : null;
      return {
        content: [...heading(T.day, !imagery() || !state.arrays.some(faceOfArray) ? null
          : state.arrays.every(faceOfArray) ? T.drawn : T.drawnPartly),
          preview === false ? h("p", { className: "secondary" }, T.noChart) : days,
          // The same room while waiting, so nothing below jumps.
          preview === false || state.lost && preview === "failed" ? null : h("div", { className: "result" }, ...(preview === null ? [busy(T.computing)]
            : preview === "failed" ? [h("p", { className: "secondary" }, T.noPreview),
              h("button", { type: "button", className: "link", on: { click: () => review() } }, T.retry)]
              : [h("p", { className: "yield", role: "status" }, h("strong", {}, fill(T.kwh, { v: fixed(preview.total_kwh, 1) })), ` ${T.onDay[state.day]}`), chart(preview)])),
          h("h2", {}, T.details),
          list(...state.arrays.map((a) => row(marked(nameOf(a), a.tilt?.source === "estimated" && a.type !== "flat"), panelsText(a), () => go("detail", a))),
            power ? row(marked(T.power, !given), power, () => go("power", null)) : null,
            ...usedInverters().map((inverter, i, all) => {
              const unknown = ratingOf(inverter).source === "estimated";
              return row(h("span", {}, all.length > 1 ? fill(T.inverterN, { n: i + 1 }) : T.inverter,
                unknown ? h("small", {}, T.noLimit) : null),
              unknown ? T.shadeunknown : fill(T.watt, { v: fixed(ratingOf(inverter).value) }), () => go("inverter", null));
            }),
            row(T.add, null, () => { go("faces", null); if (imagery() && !state.faces) loadArea(); }))],
        primary: state.lost ? [T.retry, state.lost === "save" ? save : review]
          : [state.saving ? T.saving : state.retrySave ? T.retrySave : T.save,
            preview === null || state.saving || !state.arrays.every(complete) ? null : save],
      };
    },
    power() {
      const common = state.wp || (state.arrays.every((a) => a.wp === state.arrays[0].wp) ? state.arrays[0].wp : "");
      let typed = null;
      return {
        content: [...heading(T.power, T.powerText),
          list(textRow(T.inWatt, common, (v) => { typed = v; }, numeric(String(PANEL_WP))))],
        primary: [T.done, () => {
          if (typed !== null) {
            state.wp = typed;
            for (const array of state.arrays) array.wp = "";
          }
          back();
        }],
      };
    },
    inverter() {
      const used = usedInverters();
      const label = (i) => fill(T.inverterN, { n: i + 1 });
      return {
        content: [...heading(T.inverter, T.inverterText),
          list(...state.inverters.map((inverter, i) => textRow(state.inverters.length > 1 ? label(i) : T.inWatt,
            inverter.ac, (v) => { inverter.ac = v; }, numeric(T.shadeunknown)))),
          state.inverters.length > 1 ? h("h2", {}, T.connected) : null,
          state.inverters.length > 1 ? list(...state.arrays.map((array) => row(nameOf(array),
            label(state.inverters.findIndex((i) => i.id === array.inverter)), () => {
              const ids = state.inverters.map((i) => i.id);
              array.inverter = ids[(ids.indexOf(array.inverter) + 1) % ids.length];
              render();
            }))) : null],
        primary: [T.done, back],
        link: used.length && state.inverters.length < Math.min(8, state.arrays.length) ? [T.more, () => {
          let n = 1;
          while (state.inverters.some((i) => i.id === `inverter-${n}`)) n += 1;
          state.inverters.push({ id: `inverter-${n}`, ac: "", rating: null });
          state.arrays[state.arrays.length - 1].inverter = `inverter-${n}`;
          render();
        }] : null,
      };
    },
    detail() {
      const array = state.current;
      const typeName = { pitched: T.onRoof, integrated: T.integrated, flat: T.onRack, vertical: T.onWall };
      const together = h("span", { className: "value" });
      const sum = () => { const c = capacityOf(array); together.textContent = c ? tag(fill(T.watt, { v: fixed(c.value) }), c) : "–"; };
      sum();
      return {
        content: [...heading(nameOf(array)),
          list(array.total === "" ? h("div", { className: "row" }, h("span", {}, T.count), stepper(array, sum))
            : textRow(T.totalField, array.total, (v) => { array.total = v; sum(); }, numeric("")),
          array.total === "" ? textRow(T.power, array.wp || state.wp, (v) => { array.wp = v; sum(); }, numeric(String(PANEL_WP))) : null,
          h("div", { className: "row" }, h("span", {}, T.total), together)),
          list(row(T.direction, T.names[sector(array.azimuth.value)], () => go("direction")),
            row(T.tilt, `${fixed(array.tilt.value)}°`, () => go("tilt")),
            Controls.menuRow({ label: T.mounting, value: array.type, options: Object.entries(typeName).map(([value, label]) => ({ value, label })), onChange: (value) => { array.type = value; } }),
            Controls.menuRow({ label: T.shade, hint: T.shadeNotYet, value: array.shade,
              options: ["unknown", "none", "some"].map((value) => ({ value, label: T[`shade${value}`] })), onChange: (value) => { array.shade = value; } }),
            textRow(T.name, nameOf(array), (v) => { array.name = v; array.named = true; }, { type: "text", maxLength: 120 })),
          h("button", { type: "button", className: "link danger", on: { click: (event) => {
            if (event.target.textContent !== T.removeSure) return (event.target.textContent = T.removeSure);
            state.arrays = state.arrays.filter((a) => a !== array);
            state.trail = state.trail.filter((entry) => entry.current !== array);
            if (state.arrays.length) return back();
            state.trail = [{ screen: "home", current: null }];
            show({ screen: "faces", current: null });
          } } }, T.remove)],
        primary: [T.done, () => (capacityOf(array) ? back() : say(T.needCount))],
      };
    },
    error: () => ({ content: heading(T.cannotOpen, state.problem), primary: [T.retry, start] }),
    saved() {
      const panels = state.arrays.reduce((sum, a) => sum + (number(a.panels) || 0), 0);
      const roofs = state.arrays.length === 1 ? T.oneRoof : fill(T.roofCount, { n: state.arrays.length });
      const count = panels === 1 ? T.onePanel : fill(T.panels, { n: panels });
      return {
        content: [h("div", { className: "tick", "aria-hidden": "true" }, "✓"),
          h("div", { className: "centre" }, h("h1", {}, T.saved),
            panels ? h("p", {}, fill(T.onRoofs, { p: count, r: roofs })) : null,
            state.summer ? h("p", { className: "yield" }, fill(T.summerDay, { v: fixed(state.summer) })) : null,
            h("p", { className: "secondary" }, T.savedText))],
        link: [T.adjust, () => { state.trail = [{ screen: "home", current: null }, { screen: "faces", current: null }]; state.screen = "review"; state.motion = "back"; review(); }],
        ...(MOUNTED ? { primary: [T.done, () => location.assign("/")] } : {}),
      };
    },
  };

  const STEP = { home: 1, faces: 2, review: 3 };
  const MAPPED = ["home", "faces", "direction", "review", "saved"];
  let primary = null;
  let secondary = null;
  function render() {
    document.documentElement.classList.toggle("large", parseFloat(getComputedStyle(document.documentElement).fontSize) >= 22);
    document.documentElement.lang = lang;
    $("back").textContent = T.back;
    $("back").setAttribute("aria-label", T.back);
    $("back").style.visibility = state.trail.length || MOUNTED ? "visible" : "hidden";
    const step = STEP[state.screen] || [...state.trail].reverse().map((e) => STEP[e.screen]).find(Boolean) || 3;
    if (!$("progress").children.length) $("progress").append(h("i"), h("i"), h("i"));
    [...$("progress").children].forEach((bar, i) => bar.classList.toggle("done", i < step));
    $("progress").setAttribute("aria-label", fill(T.step, { n: step }));
    $("progress").style.visibility = state.screen === "saved" ? "hidden" : "visible";
    const fixedMap = ["review", "saved"].includes(state.screen);
    $("frame").setAttribute("aria-label", fixedMap ? T.picture : T.map);
    $("frame").setAttribute("role", fixedMap ? "img" : "application");
    $("frame").tabIndex = fixedMap ? -1 : 0;
    $("message").textContent = state.message;
    guard();
    remember();
    const view = state.context || state.screen === "error" ? screens[state.screen]()
      : { content: [busy(T.opening)] };
    // The ending only shows the photo when it can show every roof.
    const showMap = Boolean(state.context) && imagery() && MAPPED.includes(state.screen)
      && (state.screen !== "review" || state.arrays.some(faceOfArray))
      && (state.screen !== "saved" || state.arrays.every(faceOfArray));
    $("map").hidden = !showMap;
    $("layout").classList.toggle("with-map", showMap);
    $("layout").dataset.screen = state.screen;
    // A redraw keeps the keyboard and VoiceOver where they were.
    const held = $("panel").contains(document.activeElement) ? document.activeElement : null;
    const heldAs = held && ["data-face", "aria-label"].find((name) => held.hasAttribute(name));
    $("panel").replaceChildren(...view.content.filter(Boolean));
    if (held && !state.motion) {
      const again = heldAs ? $("panel").querySelector(`[${heldAs}="${CSS.escape(held.getAttribute(heldAs))}"]`)
        : held.tagName === "H1" ? $("panel").querySelector("h1") : null;
      if (held.tagName === "H1") again?.setAttribute("tabindex", "-1");
      again?.focus({ preventScroll: true });
    }
    if (state.motion) {
      $("panel").classList.remove("forward", "back");
      void $("panel").offsetWidth;
      $("panel").classList.add(state.motion);
      state.motion = "";
      // VoiceOver continues at the new question.
      const title = $("panel").querySelector("h1");
      title?.setAttribute("tabindex", "-1");
      title?.focus({ preventScroll: true });
    }
    primary = view.primary?.[1] || null;
    secondary = view.link?.[1] || null;
    $("next").hidden = !view.primary;
    $("next").textContent = view.primary?.[0] || "";
    $("next").disabled = !primary;
    $("other").hidden = !view.primary && !view.link;
    $("other").classList.toggle("unused", !view.link);
    $("other").textContent = view.link?.[0] || "";
    if (!showMap) return;
    const credit = state.context.attribution;
    // 3DBAG asks for this credit with a link to its licence page.
    $("credit").replaceChildren(`${credit.imagery} · ${credit.parcel} · `,
      h("a", { href: credit.roofs_url, target: "_blank", rel: "noreferrer" }, credit.roofs));
    frameRoofs();
    mapState();
    if (!flight && !state.photoFailed) loadPhoto();
    applyCamera();
  }
  /* Typed counts change whether the step is complete, without redrawing it. */
  $("panel").addEventListener("input", refresh);
  $("panel").addEventListener("click", refresh);
  function refresh() {
    if (state.screen !== "faces" || !state.arrays.length) return;
    primary = state.arrays.every(complete) ? review : null;
    $("next").disabled = !primary;
  }

  function fromFile(context) {
    const saved = context.draft;
    if (!saved) {
      state.inverters = [{ id: "inverter-1", ac: "", rating: null }];
      return;
    }
    state.inverters = saved.inverters.map((i) => ({ id: i.id, rating: i.ac_rating_w,
      // The wizard's own estimate stays open, so it follows the panels.
      ac: i.ac_rating_w.basis === UNKNOWN_RATING ? "" : String(i.ac_rating_w.value) }));
    state.arrays = saved.arrays.map((a) => {
      const type = a.mounting === "insulated_back" ? "integrated"
        : a.mounting === "close_mount" ? "pitched" : a.tilt_deg.value >= 80 ? "vertical" : "flat";
      const each = /^(\d+) x (\d+(?:\.\d+)?) Wp$/.exec(a.capacity_wp.basis || "");
      const assumed = a.capacity_wp.source === "estimated" && each && Number(each[2]) === PANEL_WP;
      return { id: a.id, name: a.name, named: true, inverter: a.inverter, type, azimuth: a.azimuth_deg, tilt: a.tilt_deg,
        panels: each ? each[1] : "", counted: a.capacity_wp.source === "confirmed", wp: each && !assumed ? each[2] : "",
        total: each ? "" : String(a.capacity_wp.value), capacity: a.capacity_wp, shade: a.shade, face: null, ref: a.roof_ref };
    });
    // A name the wizard made up keeps following the roof.
    for (const array of state.arrays) {
      const made = describe(array);
      array.named = !(array.name === made || array.name.startsWith(`${made} (`) && /^\(\d+\)$/.test(array.name.slice(made.length + 1)));
    }
  }

  /* What was entered survives a reload of this tab, and nothing else: it is
     cleared on saving and ignored when the file has changed meanwhile. */
  const KEY = "habiwise-solar-wizard";
  function remember() {
    if (!state.context || state.screen === "saved" || state.screen === "error") return;
    const screens = [...state.trail.map((e) => e.screen), state.screen];
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ base: state.base, arrays: state.arrays, inverters: state.inverters,
        wp: state.wp, anchor: state.anchor || null,
        at: screens.includes("review") ? "review" : screens.includes("faces") ? "faces" : "home" }));
    } catch { /* private mode: the wizard works, a reload starts over */ }
  }
  function forget() {
    try { sessionStorage.removeItem(KEY); } catch { /* nothing kept */ }
  }
  function recall(context) {
    try {
      const kept = JSON.parse(sessionStorage.getItem(KEY));
      return kept && kept.base === context.base && (kept.arrays.length || kept.at !== "home") ? kept : null;
    } catch { return null; }
  }

  /* The browser's back (and iOS's swipe) goes one step back, not away. */
  let guarded = false;
  function guard() {
    if (guarded || !state.trail.length) return;
    history.pushState(1, "");
    guarded = true;
  }
  window.addEventListener("popstate", () => {
    guarded = false;
    if (state.trail.length) back();
  });

  $("mapstate-retry").addEventListener("click", () => {
    loadPhoto();
    render();
  });
  $("panel").addEventListener("input", remember);
  $("back").addEventListener("click", back);
  $("next").addEventListener("click", () => primary?.());
  $("other").addEventListener("click", () => secondary?.());
  function start() {
    state.screen = "home";
    state.context = null;
    render();
    api("api/context").then((context) => {
      state.context = context;
      state.base = context.base;
      fromFile(context);
      const kept = recall(context);
      if (kept) Object.assign(state, { arrays: kept.arrays, inverters: kept.inverters, wp: kept.wp });
      if (context.imagery) {
        state.view = { ...(kept?.anchor || context.home), span: 50 };
        mapState();
        loadParcel();
      } else if (kept) state.faces = [];
      if (kept && kept.at !== "home") {
        state.trail = [{ screen: "home", current: null }];
        if (kept.at === "review" && kept.arrays.every(complete)) {
          state.trail.push({ screen: "faces", current: null });
          state.screen = "review";
          return review();
        }
        state.screen = "faces";
        return render();
      }
      render();
      // A saved installation opens at the solar day.
      if (state.arrays.length) review();
    }).catch((error) => {
      state.screen = "error";
      state.problem = error.code === "token" ? T.token : error.code === "offline" ? T.offline : T.failed;
      render();
    });
  }
  start();
})();
