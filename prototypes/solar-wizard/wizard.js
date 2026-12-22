/* Solar setup wizard. One question per screen; all data goes to the local
   wizard process only. The language follows the device. */
"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const R = 6378137;
  const lang = (navigator.language || "nl").startsWith("nl") ? "nl" : "en";
  const T = window.STRINGS[lang];
  const token = location.hash.slice(1);
  const ROOF = "3DBAG roof surface";
  const state = {
    context: null, screen: "home", trail: [], view: null,
    arrays: [], inverters: [], base: null, current: null,
    faces: null, parcel: [], wp: "", day: "today", preview: null, message: "",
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
  const sector = (deg) => Math.round(deg / 45) % 8;
  const heading = (title, text) => [h("h1", {}, title), text ? h("p", { className: "secondary" }, text) : null];
  const list = (...rows) => h("div", { className: "list" }, ...rows);
  const row = (label, value, click) => click
    ? h("button", { type: "button", className: value === null ? "row disclose" : "row", on: { click } },
      h("span", {}, label), value === null ? null : h("span", { className: "value" }, value))
    : h("div", { className: "row" }, h("span", {}, label), h("span", { className: "value" }, value));
  const textRow = (label, value, change, props) => h("label", { className: "row" }, h("span", {}, label),
    h("input", { value, ...props, on: { input: (e) => change(e.target.value) } }));

  async function api(path, body) {
    const response = await fetch(path, {
      method: body ? "POST" : "GET",
      headers: { "X-Habiwise-Token": token, ...(body && { "Content-Type": "application/json" }) },
      body: body ? JSON.stringify(body) : undefined,
    });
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
  const fail = (error) => say(T[error.code === "token" || error.code === "conflict" ? error.code : "failed"]);

  /* ---------- map: drag to move, pinch or scroll to zoom, tap a roof ---------- */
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
  /* The square image covers the frame, so one scale applies to both axes. */
  function frame() {
    const box = $("frame").getBoundingClientRect();
    const scale = Math.max(box.width, box.height) / 1024;
    return { box, scale };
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

  let photoKey = "";
  async function loadPhoto() {
    const { lat, lon, span } = state.view;
    const key = `${lat.toFixed(7)},${lon.toFixed(7)},${span}`;
    if (key === photoKey) return;
    photoKey = key;
    try {
      const blob = await api(`/api/imagery?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}&span=${span}`);
      if (key !== photoKey) return;
      URL.revokeObjectURL($("photo").src);
      $("photo").src = URL.createObjectURL(blob);
      $("photo").style.transform = $("overlay").style.transform = "";
      drawMap();
    } catch (error) {
      photoKey = "";
      fail(error);
    }
  }
  let parcelRun = 0;
  function loadParcel() {
    const run = ++parcelRun;
    const { lat, lon } = state.view;
    // The outline only helps to recognise the home; the flow works without it.
    api(`/api/parcel?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}`)
      .then((result) => { if (run === parcelRun) { state.parcel = result.outline; drawMap(); } })
      .catch(() => {});
  }
  let areaRun = 0;
  async function loadArea() {
    const run = ++areaRun;
    const at = `lat=${state.view.lat.toFixed(7)}&lon=${state.view.lon.toFixed(7)}`;
    state.faces = null;
    // An enrichment: the roof can also be set by hand when this is unavailable.
    const result = await api(`/api/roofs?${at}`).catch(() => ({ surfaces: [] }));
    if (run !== areaRun) return;
    // Sheds, gutters and dormer cheeks would only add noise to the choice.
    state.faces = result.surfaces.filter((f) => area(f.outline) >= 6);
    render();
  }
  function area(outline) {
    const points = outline.map(([lat, lon]) => merc(lat, lon));
    const k = Math.cos(outline[0][0] * Math.PI / 180) ** 2;
    return Math.abs(points.reduce((sum, [x, y], i) => {
      const [x2, y2] = points[(i + 1) % points.length];
      return sum + x * y2 - x2 * y;
    }, 0)) / 2 * k;
  }
  /* The faces on the household's own plot; all of them when the plot is unknown. */
  function ownFaces() {
    const all = state.faces || [];
    if (!state.parcel.length) return all;
    const plot = state.parcel.map(toPixel);
    const own = all.filter((face) => {
      const corners = face.outline.map(toPixel);
      const centre = corners.reduce((a, p) => [a[0] + p[0] / corners.length, a[1] + p[1] / corners.length], [0, 0]);
      return within(centre, plot);
    });
    return own.length ? own : all;
  }
  const within = ([x, y], polygon) => polygon.reduce((inside, [x1, y1], i) => {
    const [x2, y2] = polygon[(i + 1) % polygon.length];
    return (y1 > y) !== (y2 > y) && x < x1 + (y - y1) / (y2 - y1) * (x2 - x1) ? !inside : inside;
  }, false);
  const arrayOfFace = (face) => state.arrays.find((a) => a.face === face.id);

  function drawMap() {
    const svg = $("overlay");
    svg.replaceChildren();
    if (!state.view || $("map").hidden) return;
    const points = (outline) => outline.map((p) => toPixel(p).join(",")).join(" ");
    if (state.parcel.length) svg.append(s("polygon", { class: "parcel", points: points(state.parcel) }));
    const faces = state.screen === "home" ? [] : ownFaces();
    for (const face of faces) {
      const owner = arrayOfFace(face);
      const current = owner && owner === state.current;
      if (state.screen !== "faces" && !current) continue;
      svg.append(s("polygon", { class: current ? "face current" : owner ? "face chosen" : "face", points: points(face.outline) }));
      if (state.screen === "faces" && face.azimuth_deg !== null && area(face.outline) >= 12) {
        const centre = face.outline.map(toPixel).reduce((a, p) => [a[0] + p[0] / face.outline.length, a[1] + p[1] / face.outline.length], [0, 0]);
        svg.append(s("text", { class: "label", x: centre[0], y: centre[1] },
          owner ? "✓" : T.points[sector(face.azimuth_deg)]));
      }
    }
    if (state.screen === "home" && !state.parcel.length) svg.append(s("circle", { class: "pin", cx: 512, cy: 512, r: 14 }));
    if (state.screen === "direction" && state.current.azimuth) {
      const g = s("g", { transform: `translate(512 512) rotate(${state.current.azimuth.value})` });
      g.append(s("path", { class: "beam", d: "M0 -120 L38 -52 L14 -62 L14 40 L-14 40 L-14 -62 L-38 -52 Z" }));
      svg.append(g);
    }
  }

  const pointers = new Map();
  let gesture = null;
  function zoomTo(factor) {
    const spans = state.context.spans;
    const target = state.view.span / factor;
    const span = spans.reduce((a, b) => (Math.abs(Math.log(b / target)) < Math.abs(Math.log(a / target)) ? b : a));
    $("photo").style.transform = $("overlay").style.transform = "";
    if (span === state.view.span) return;
    state.view.span = span;
    loadPhoto();
    drawMap();
  }
  const spread = () => {
    const [a, b] = [...pointers.values()];
    return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
  };
  $("frame").addEventListener("pointerdown", (event) => {
    if (!imagery()) return;
    $("frame").setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, event);
    if (pointers.size === 1) gesture = { start: toImage(event), moved: false, pinch: 0, factor: 1 };
    else if (pointers.size === 2 && gesture) Object.assign(gesture, { pinch: spread(), moved: true });
  });
  $("frame").addEventListener("pointermove", (event) => {
    if (!gesture || !pointers.has(event.pointerId)) return;
    pointers.set(event.pointerId, event);
    let shift = "";
    if (pointers.size === 2 && gesture.pinch) {
      gesture.factor = spread() / gesture.pinch;
      shift = `scale(${gesture.factor})`;
    } else if (pointers.size === 1 && !gesture.pinch) {
      const now = toImage(event);
      const [dx, dy] = [now[0] - gesture.start[0], now[1] - gesture.start[1]];
      if (Math.hypot(dx, dy) * frame().scale > 8) gesture.moved = true;
      if (!gesture.moved) return;
      const { scale } = frame();
      shift = `translate(${dx * scale}px, ${dy * scale}px)`;
    } else return;
    $("photo").style.transform = $("overlay").style.transform = shift;
  });
  function release(event) {
    if (!gesture || !pointers.delete(event.pointerId) || pointers.size) return;
    const { start, moved, pinch, factor } = gesture;
    gesture = null;
    if (pinch) return zoomTo(factor);
    const end = toImage(event);
    if (moved) {
      const [lat, lon] = geoOf([512 - (end[0] - start[0]), 512 - (end[1] - start[1])]);
      Object.assign(state.view, { lat, lon });
      // The photo stays where the finger left it until the new one arrives.
      $("overlay").style.transform = "";
      loadPhoto();
      drawMap();
      if (state.screen === "home") loadParcel();
    } else if (state.screen === "faces") tapFace(end);
  }
  $("frame").addEventListener("pointerup", release);
  $("frame").addEventListener("pointercancel", release);
  $("frame").addEventListener("wheel", (event) => {
    if (!imagery()) return;
    event.preventDefault();
    zoomTo(event.deltaY < 0 ? 2 : 0.5);
  }, { passive: false });
  window.addEventListener("resize", drawMap);

  function tapFace(point) {
    // The smallest face under the finger is the one meant (a dormer on a roof).
    const face = ownFaces().filter((f) => within(point, f.outline.map(toPixel)))
      .sort((a, b) => area(a.outline) - area(b.outline))[0];
    if (!face) return;
    const owner = arrayOfFace(face);
    if (owner) state.arrays = state.arrays.filter((a) => a !== owner);
    else if (state.arrays.length < 16) state.arrays.push(fromFace(face));
    render();
  }

  /* ---------- arrays ---------- */
  function newArray() {
    let index = 1;
    while (state.arrays.some((a) => a.id === `array-${index}`)) index += 1;
    return { id: `array-${index}`, name: `${T.roof} ${index}`, inverter: state.inverters[0].id,
      type: "pitched", azimuth: null, tilt: null, panels: "", wp: "", total: "", capacity: null,
      shade: "unknown", face: null };
  }
  function fromFace(face) {
    const array = newArray();
    array.face = face.id;
    const flat = face.tilt_deg < 10;
    array.type = flat ? "flat" : "pitched";
    if (face.azimuth_deg !== null && !flat)
      array.azimuth = { value: Math.round(face.azimuth_deg * 10) / 10 % 360, source: "derived", basis: ROOF };
    // A flat roof says nothing about the rack standing on it.
    array.tilt = flat ? { value: 10, source: "estimated", basis: "flat-roof rack, not measured" }
      : { value: Math.round(face.tilt_deg), source: "derived", basis: ROOF };
    return array;
  }
  function capacityOf(array) {
    const panels = number(array.panels);
    const wp = number(array.wp || state.wp);
    if (array.total === "" && panels > 0 && wp > 0)
      return { value: panels * wp, source: "confirmed", basis: `${panels} x ${wp} Wp` };
    const total = number(array.total);
    if (!(total > 0)) return null;
    // An untouched value from the file keeps its recorded source.
    return array.capacity?.value === total ? array.capacity : { value: total, source: "confirmed" };
  }
  const pending = () => state.arrays.filter((a) => !a.done);
  const wpOn = (id) => state.arrays.filter((a) => a.inverter === id)
    .reduce((sum, a) => sum + (capacityOf(a)?.value || 0), 0);
  const usedInverters = () => state.inverters.filter((i) => state.arrays.some((a) => a.inverter === i.id));
  function ratingOf(inverter) {
    if (inverter.unknown)
      return { value: wpOn(inverter.id), source: "estimated", basis: "unknown; set to total panel capacity" };
    const value = number(inverter.ac);
    if (!(value > 0)) return null;
    return inverter.rating?.value === value ? inverter.rating : { value, source: "confirmed" };
  }
  function draft() {
    const mounting = { pitched: "close_mount", integrated: "insulated_back", flat: "open_rack", vertical: "open_rack" };
    return {
      inverters: usedInverters().map((i) => ({ id: i.id, ac_rating_w: ratingOf(i) })),
      arrays: state.arrays.map((a) => ({
        id: a.id, name: a.name.trim() || a.id, inverter: a.inverter, mounting: mounting[a.type],
        capacity_wp: capacityOf(a), azimuth_deg: a.azimuth, tilt_deg: a.tilt, shade: a.shade,
      })),
    };
  }

  /* ---------- screens ---------- */
  function go(screen, current = state.current) {
    state.trail.push({ screen: state.screen, current: state.current });
    Object.assign(state, { screen, current, message: "" });
    render();
    $("panel").scrollTop = 0;
  }
  function back() {
    const previous = state.trail.pop();
    if (!previous) return;
    // A hand-made array abandoned before it is complete is dropped.
    if (state.screen === "direction" && state.current && !state.current.done && !state.current.face)
      state.arrays = state.arrays.filter((a) => a !== state.current);
    if (state.screen === "count") state.current.done = false;
    Object.assign(state, previous, { message: "" });
    if (state.screen === "review") review();
    else render();
  }
  /* The next unanswered question after the roofs are chosen. */
  function proceed() {
    const array = pending()[0];
    if (array) return go(!array.azimuth ? "direction" : !array.tilt ? "pitch" : "count", array);
    if (!state.wp && state.arrays.some((a) => a.total === "" && !a.wp)) return go("power", null);
    if (usedInverters().some((i) => !ratingOf(i))) return go("inverter", null);
    return review();
  }
  function addByHand() {
    const array = newArray();
    state.arrays.push(array);
    go("direction", array);
  }
  async function review() {
    state.preview = null;
    if (state.screen !== "review") go("review", null);
    else render();
    try {
      const year = new Date().getFullYear();
      const now = new Date();
      const day = { today: `${year}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`,
        summer: `${year}-06-21`, winter: `${year}-12-21` }[state.day];
      state.preview = (await api("/api/preview", { draft: draft(), date: day })).preview || false;
    } catch (error) { fail(error); }
    render();
  }
  async function save() {
    try {
      const result = await api("/api/save", { draft: draft(), base: state.base, confirm: true });
      state.base = result.base;
      state.trail = [];
      state.screen = "saved";
    } catch (error) { fail(error); }
    render();
  }

  function compass(array) {
    const dial = s("svg", { viewBox: "-100 -100 200 200", class: "compass", role: "slider", tabindex: "0",
      "aria-label": T.direction, "aria-valuemin": 0, "aria-valuemax": 359,
      "aria-valuenow": Math.round(array.azimuth?.value ?? 180) });
    dial.append(s("circle", { r: 98, fill: "#1c1c1e" }));
    const needle = s("g", {});
    T.points.forEach((name, index) => {
      const a = index * Math.PI / 4;
      dial.append(s("text", { x: 78 * Math.sin(a), y: -78 * Math.cos(a) + 6, "text-anchor": "middle",
        fill: index % 2 ? "rgba(235,235,245,.4)" : "#fff", "font-size": index % 2 ? 13 : 18 }, name));
    });
    needle.append(s("path", { d: "M0 -60 L18 -26 L5 -31 L5 42 L-5 42 L-5 -31 L-18 -26 Z", fill: "#ffb340" }));
    dial.append(needle);
    const readout = h("p", { className: "big", style: "text-align:center" });
    const show = () => {
      needle.setAttribute("transform", `rotate(${array.azimuth?.value ?? 180})`);
      needle.setAttribute("opacity", array.azimuth ? 1 : 0.35);
      readout.textContent = array.azimuth ? `${T.names[sector(array.azimuth.value)]} · ${fixed(array.azimuth.value)}°` : "–";
      dial.setAttribute("aria-valuetext", readout.textContent);
      drawMap();
    };
    const set = (value) => {
      array.azimuth = { value: ((value % 360) + 360) % 360, source: "confirmed" };
      say("");
      show();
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
    queueMicrotask(show);
    return [readout, dial];
  }

  function chart(preview) {
    const max = Math.max(100, ...preview.total_w);
    const step = max > 4000 ? 2000 : max > 1500 ? 1000 : max > 600 ? 500 : 100;
    const top = Math.ceil(max / step) * step;
    const x = (i) => 40 + i / preview.hours.length * 312;
    const y = (w) => 150 - w / top * 140;
    const svg = s("svg", { viewBox: "0 0 360 176", class: "chart", role: "img",
      "aria-label": T.kwh.replace("{v}", fixed(preview.total_kwh, 1)) });
    for (let w = 0; w <= top; w += step) {
      svg.append(s("line", { x1: 40, x2: 352, y1: y(w), y2: y(w), stroke: "#38383a" }));
      svg.append(s("text", { x: 34, y: y(w) + 4, "text-anchor": "end" }, w >= 1000 ? `${fixed(w / 1000, 1)}k` : w));
    }
    preview.hours.forEach((hour, i) => {
      if (hour % 6 === 0) svg.append(s("text", { x: x(i), y: 170, "text-anchor": "middle" }, `${hour}:00`));
    });
    // Each value is the mean over its hour, so it sits in the middle of it.
    const points = preview.total_w.map((w, i) => `${x(i + 0.5)},${y(w)}`).join(" ");
    svg.append(s("polygon", { points: `${x(0.5)},${y(0)} ${points} ${x(preview.hours.length - 0.5)},${y(0)}`, fill: "rgba(255,179,64,.25)" }));
    svg.append(s("polyline", { points, fill: "none", stroke: "#ffb340", "stroke-width": 3, "stroke-linejoin": "round" }));
    return svg;
  }

  const summary = (a) => `${a.azimuth ? T.points[sector(a.azimuth.value)] : "–"} · ${fixed(a.tilt?.value ?? 0)}° · ${fixed((capacityOf(a)?.value || 0))} Wp`;

  /* Each screen: its content, the one filled button, and at most one link. */
  const screens = {
    home() {
      const map = imagery();
      return {
        content: heading(map ? T.home : T.homeNoMap, map ? T.homeText : T.homeNoMapText),
        primary: [map ? T.homeYes : T.start, () => {
          if (state.arrays.length) return review();
          if (!map) return addByHand();
          go("faces");
          loadArea();
        }],
      };
    },
    faces() {
      const loading = state.faces === null;
      const none = !loading && !state.faces.length;
      return {
        content: heading(T.faces, loading ? T.loading : none ? T.noFaces : T.facesText),
        primary: none ? [T.manualOnly, addByHand] : [T.next, state.arrays.length ? proceed : null],
        link: loading || none ? null : [T.manual, addByHand],
      };
    },
    direction() {
      const array = state.current;
      return {
        content: [...heading(T.which, T.whichText), ...compass(array)],
        primary: [T.next, () => {
          if (!array.azimuth) return say(T.needDirection);
          if (array.done) return back();
          if (array.tilt) return proceed();
          go("pitch");
        }],
      };
    },
    pitch() {
      const array = state.current;
      const choose = (type, tilt) => {
        array.type = type;
        array.tilt = { value: tilt, source: "estimated", basis: "mounting-type estimate, not measured" };
        if (array.done) back(); else proceed();
      };
      return {
        content: [...heading(T.pitch),
          list(row(T.pitched, `${T.estimate} 35°`, () => choose("pitched", 35)),
            row(T.flat, `${T.estimate} 10°`, () => choose("flat", 10)),
            row(T.vertical, "90°", () => choose("vertical", 90)),
            row(T.other, null, () => { array.tilt ||= { value: 35, source: "confirmed" }; go("tilt"); }))],
      };
    },
    tilt() {
      const array = state.current;
      const readout = h("p", { className: "big", style: "text-align:center" }, `${fixed(array.tilt.value)}°`);
      return {
        content: [...heading(T.tilt), readout, h("input", { type: "range", min: 0, max: 90, value: array.tilt.value,
          "aria-label": T.tilt, on: { input: (e) => {
            array.tilt = { value: Number(e.target.value), source: "confirmed" };
            readout.textContent = `${e.target.value}°`;
          } } })],
        primary: [T.done, () => (array.done ? back() : proceed())],
      };
    },
    count() {
      const array = state.current;
      const faces = state.arrays.length;
      const input = h("input", { type: "number", inputMode: "numeric", min: 1, value: array.panels,
        placeholder: "0", "aria-label": T.panels, on: { input: (e) => { array.panels = e.target.value; array.total = ""; } } });
      const nudge = (by) => h("button", { type: "button", "aria-label": by > 0 ? "+1" : "−1", on: { click: () => {
        array.panels = String(Math.max(1, (number(array.panels) || 0) + by));
        array.total = "";
        input.value = array.panels;
      } } }, by > 0 ? "+" : "−");
      return {
        content: [
          faces > 1 ? h("p", { className: "secondary" }, T.countOf.replace("{n}", state.arrays.indexOf(array) + 1).replace("{m}", faces)) : null,
          ...heading(T.count), h("div", { className: "stepper" }, nudge(-1), input, nudge(1)),
          list(row(`${T.points[sector(array.azimuth.value)]} · ${fixed(array.tilt.value)}°`, T.adjust, () => go("detail")))],
        primary: [T.next, () => {
          if (!(number(array.panels) > 0)) return say(T.needCount);
          array.done = true;
          proceed();
        }],
      };
    },
    power() {
      return {
        content: [...heading(T.power, T.powerText),
          list(textRow(T.powerUnit, state.wp, (v) => { state.wp = v; }, { type: "number", inputMode: "numeric", placeholder: "400" }))],
        primary: [T.next, () => (number(state.wp) > 0 ? proceed() : say(T.needPower))],
      };
    },
    inverter() {
      const used = usedInverters();
      return {
        content: [...heading(T.inverter, T.inverterText),
          list(...used.map((inverter, i) => textRow(used.length > 1 ? `${T.inverterName} ${i + 1}` : "W",
            inverter.unknown ? "" : inverter.ac, (v) => { inverter.ac = v; inverter.unknown = false; },
            { type: "number", inputMode: "numeric", placeholder: "3600" })))],
        primary: [T.next, () => (used.every(ratingOf) ? review() : say(T.needPower))],
        link: [T.inverterUnknown, () => {
          for (const inverter of used) if (!ratingOf(inverter)) inverter.unknown = true;
          review();
        }],
      };
    },
    detail() {
      const array = state.current;
      const cycle = (key, values) => () => { array[key] = values[(values.indexOf(array[key]) + 1) % values.length]; render(); };
      const typeName = { pitched: T.onRoof, integrated: T.integrated, flat: T.flat, vertical: T.vertical };
      return {
        content: [...heading(array.name),
          list(textRow(T.name, array.name, (v) => { array.name = v; }, { type: "text", maxLength: 120 }),
            row(T.direction, `${T.points[sector(array.azimuth.value)]} ${fixed(array.azimuth.value)}°`, () => go("direction")),
            row(T.tilt, `${fixed(array.tilt.value)}°`, () => go("tilt")),
            row(T.mounted, typeName[array.type], cycle("type", ["pitched", "integrated", "flat", "vertical"])),
            row(T.shade, T[`shade${array.shade}`], cycle("shade", ["unknown", "none", "some"]))),
          list(textRow(T.panels, array.panels, (v) => { array.panels = v; array.total = ""; }, { type: "number", inputMode: "numeric" }),
            textRow(`${T.power} (Wp)`, array.wp || state.wp, (v) => { array.wp = v; array.total = ""; }, { type: "number", inputMode: "numeric" }),
            textRow(`${T.total} (Wp)`, array.total, (v) => { array.total = v; }, { type: "number", inputMode: "numeric" })),
          state.inverters.length > 1 ? list(row(T.which_inverter,
            `${T.inverterName} ${state.inverters.findIndex((i) => i.id === array.inverter) + 1}`,
            cycle("inverter", state.inverters.map((i) => i.id)))) : null,
          state.inverters.length < 8 && state.arrays.length > 1 ? list(row(T.more, null, () => {
            let n = 1;
            while (state.inverters.some((i) => i.id === `inverter-${n}`)) n += 1;
            state.inverters.push({ id: `inverter-${n}`, ac: "", unknown: false, rating: null });
            array.inverter = `inverter-${n}`;
            render();
          })) : null,
          h("button", { type: "button", className: "link danger", on: { click: () => {
            state.arrays = state.arrays.filter((a) => a !== array);
            // Skip the screens that belonged to the removed roof face.
            state.trail = state.trail.filter((entry) => entry.current !== array);
            if (state.arrays.length) return review();
            state.trail = [];
            state.screen = "home";
            render();
          } } }, T.remove)],
        primary: [T.done, () => (!array.done || capacityOf(array) ? back() : say(T.needPower))],
      };
    },
    review() {
      const preview = state.preview;
      const days = h("div", { className: "segmented", role: "group" }, ...["today", "summer", "winter"].map((day) =>
        h("button", { type: "button", "aria-pressed": String(state.day === day),
          on: { click: () => { state.day = day; review(); } } }, T[day])));
      const missing = usedInverters().some((i) => !ratingOf(i)) || pending().length;
      return {
        content: [...heading(T.review, preview === false ? T.noChart : T.reviewText),
          preview === false ? null : days,
          preview ? h("p", { className: "big" }, T.kwh.replace("{v}", fixed(preview.total_kwh, 1))) : null,
          preview ? chart(preview) : null,
          list(...state.arrays.map((a) => row(a.name, summary(a), () => go("detail", a)))),
          list(...usedInverters().map((i) => row(T.inverterName,
            ratingOf(i) ? `${fixed(ratingOf(i).value)} W${i.unknown ? ` (${T.estimate.toLowerCase()})` : ""}` : "–",
            () => { i.unknown = false; go("inverter", null); })),
          row(T.add, null, () => (imagery() ? (go("faces", null), state.faces ?? loadArea()) : addByHand())))],
        primary: [T.save, preview === null || missing ? null : save],
      };
    },
    saved: () => ({ content: heading(T.saved, T.savedText) }),
  };

  const ORDER = { home: 0.08, faces: 0.25, direction: 0.4, pitch: 0.45, tilt: 0.45, count: 0.55,
    power: 0.7, inverter: 0.8, detail: 0.9, review: 0.92, saved: 1 };
  const MAPPED = ["home", "faces", "direction", "count"];
  let primary = null;
  let secondary = null;
  function render() {
    document.documentElement.lang = lang;
    $("back").textContent = `‹ ${T.back}`;
    $("back").style.visibility = state.trail.length ? "visible" : "hidden";
    $("progress").firstElementChild.style.width = `${ORDER[state.screen] * 100}%`;
    $("frame").setAttribute("aria-label", T.map);
    $("message").textContent = state.message;
    const view = state.context ? screens[state.screen]() : { content: [] };
    const showMap = Boolean(state.context) && imagery() && MAPPED.includes(state.screen);
    $("map").hidden = !showMap;
    $("layout").classList.toggle("with-map", showMap);
    $("layout").dataset.screen = state.screen;
    $("panel").replaceChildren(...view.content.filter(Boolean));
    primary = view.primary?.[1] || null;
    secondary = view.link?.[1] || null;
    $("next").hidden = !view.primary;
    $("next").textContent = view.primary?.[0] || "";
    $("next").disabled = !primary;
    $("other").hidden = !view.link;
    $("other").textContent = view.link?.[0] || "";
    if (!showMap) return;
    const credit = state.context.attribution;
    // 3DBAG asks for this credit with a link to its licence page.
    $("credit").replaceChildren(`${credit.imagery} · ${credit.parcel} · `,
      h("a", { href: credit.roofs_url, target: "_blank", rel: "noreferrer" }, credit.roofs));
    loadPhoto();
    drawMap();
  }

  function fromFile(context) {
    const saved = context.draft;
    if (!saved) {
      state.inverters = [{ id: "inverter-1", ac: "", unknown: false, rating: null }];
      return;
    }
    state.inverters = saved.inverters.map((i) => ({ id: i.id, ac: i.ac_rating_w.value, unknown: false, rating: i.ac_rating_w }));
    state.arrays = saved.arrays.map((a) => {
      const type = a.mounting === "insulated_back" ? "integrated"
        : a.mounting === "close_mount" ? "pitched" : a.tilt_deg.value >= 80 ? "vertical" : "flat";
      const each = /^(\d+) x (\d+(?:\.\d+)?) Wp$/.exec(a.capacity_wp.basis || "");
      return { id: a.id, name: a.name, inverter: a.inverter, type, azimuth: a.azimuth_deg, tilt: a.tilt_deg,
        panels: each ? each[1] : "", wp: each ? each[2] : "", total: each ? "" : String(a.capacity_wp.value),
        capacity: a.capacity_wp, shade: "unknown", face: null, done: true };
    });
  }

  $("back").addEventListener("click", back);
  $("next").addEventListener("click", () => primary?.());
  $("other").addEventListener("click", () => secondary?.());
  render();
  api("/api/context").then((context) => {
    state.context = context;
    state.base = context.base;
    fromFile(context);
    if (context.imagery) {
      state.view = { ...context.home, span: 50 };
      loadParcel();
    }
    render();
  }).catch(fail);
})();
