/* Solar setup wizard. All data goes to the local wizard process only. */
"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const R = 6378137;
  const COLOURS = ["#64d2ff", "#30d158", "#bf5af2", "#ff9f0a", "#ff453a", "#5e5ce6"];
  const MOUNTINGS = {
    pitched: { mounting: "close_mount", estimate: 35 },
    flat: { mounting: "open_rack", estimate: 10 },
    integrated: { mounting: "insulated_back", estimate: 35 },
    vertical: { mounting: "open_rack", estimate: 90 },
  };
  const token = location.hash.slice(1);
  const state = {
    lang: (navigator.language || "nl").startsWith("nl") ? "nl" : "en",
    step: 0, context: null, arrays: [], inverters: [], base: null,
    editing: null, view: null, mode: "move", surfaces: null, match: null,
    day: null, preview: null, confirmed: false, saved: false, message: "",
  };
  const t = (key) => window.STRINGS[state.lang][key];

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
  const button = (label, click, extra) =>
    h("button", { type: "button", className: "button", ...extra, on: { click } }, label);
  const badge = (source) => h("span", { className: `badge ${source}` }, t(source));
  const number = (value) => {
    const parsed = Number(String(value).replace(",", "."));
    return String(value).trim() !== "" && Number.isFinite(parsed) ? parsed : null;
  };
  const fixed = (value, digits = 1) =>
    value.toLocaleString(state.lang, { maximumFractionDigits: digits });
  const compassName = (deg) => t("points")[Math.round(deg / 45) % 8];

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
  const fail = (error) =>
    say(error.code === "token" ? t("token") : `${t("failed")} ${error.message}`);

  /* ---------- map ---------- */
  const merc = (lat, lon) => [R * lon * Math.PI / 180, R * Math.asinh(Math.tan(lat * Math.PI / 180))];
  const unmerc = (x, y) => [Math.atan(Math.sinh(y / R)) * 180 / Math.PI, x / R * 180 / Math.PI];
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
  function toGeo([px, py]) {
    const e = extent();
    return unmerc(e.left + px / 1024 * e.size, e.top - py / 1024 * e.size);
  }
  const hasImagery = () => Boolean(state.context?.imagery && state.view);

  let photoKey = "";
  async function loadPhoto() {
    const { lat, lon, span } = state.view;
    const key = `${lat.toFixed(7)},${lon.toFixed(7)},${span}`;
    if (key === photoKey) return;
    photoKey = key;
    $("mapnote").textContent = t("loading");
    try {
      const blob = await api(`/api/imagery?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}&span=${span}`);
      if (key !== photoKey) return;
      URL.revokeObjectURL($("photo").src);
      $("photo").src = URL.createObjectURL(blob);
      $("photo").style.transform = "";
      hint();
    } catch (error) {
      photoKey = "";
      $("mapnote").textContent = t("noPhoto");
      fail(error);
    }
  }
  function hint() {
    $("mapnote").textContent =
      t({ move: "hintMove", corners: "hintCorners", arrow: "hintArrow" }[state.mode]);
  }

  function drawMap() {
    const svg = $("overlay");
    svg.replaceChildren();
    if (!state.view) return;
    const points = (list) => list.map((p) => toPixel(p).join(",")).join(" ");
    for (const surface of state.editing ? state.surfaces || [] : []) {
      const matched = state.match?.surface?.id === surface.id;
      svg.append(s("polygon", { class: matched ? "roof match" : "roof", points: points(surface.outline) }));
    }
    for (const array of state.arrays) {
      if (array.id !== state.editing?.id && array.outline.length > 2)
        svg.append(s("polygon", { class: "outline other", points: points(array.outline) }));
    }
    const array = state.editing;
    if (!array) {
      if (state.step === 0) svg.append(s("circle", { class: "home", cx: 512, cy: 512, r: 26 }));
      return;
    }
    if (array.outline.length > 1)
      svg.append(s(array.outline.length > 2 ? "polygon" : "polyline", { class: "outline", points: points(array.outline) }));
    if (state.mode === "corners")
      for (const point of array.outline) {
        const [cx, cy] = toPixel(point);
        svg.append(s("circle", { class: "corner", cx, cy, r: 13 }));
      }
    if (array.arrow.length) {
      const [a, b] = array.arrow.map(toPixel);
      svg.append(s("circle", { class: "arrowhead", cx: a[0], cy: a[1], r: 11 }));
      if (b) {
        const angle = Math.atan2(b[1] - a[1], b[0] - a[0]);
        const wing = (turn) => [b[0] - 34 * Math.cos(angle + turn), b[1] - 34 * Math.sin(angle + turn)].join(",");
        svg.append(s("line", { class: "arrow", x1: a[0], y1: a[1], x2: b[0], y2: b[1] }));
        svg.append(s("polygon", { class: "arrowhead", points: `${b.join(",")} ${wing(0.5)} ${wing(-0.5)}` }));
      }
    }
  }

  function drawTools() {
    const tools = [];
    const mode = (name, label) => h("button", {
      type: "button", className: "chip", "aria-pressed": String(state.mode === name),
      on: { click: () => { state.mode = name; drawTools(); drawMap(); hint(); } },
    }, label);
    if (state.editing) tools.push(mode("move", t("move")), mode("corners", t("corners")), mode("arrow", t("arrow")));
    const spans = state.context.spans;
    const zoom = (step, label, text) => h("button", {
      type: "button", className: "chip", title: label, "aria-label": label,
      disabled: !spans[spans.indexOf(state.view.span) + step],
      on: { click: () => { state.view.span = spans[spans.indexOf(state.view.span) + step]; drawTools(); loadPhoto(); drawMap(); } },
    }, text);
    tools.push(zoom(-1, t("zoomIn"), "+"), zoom(1, t("zoomOut"), "−"));
    if (state.editing) {
      tools.push(button(t("undo"), () => {
        const list = state.mode === "arrow" ? state.editing.arrow : state.editing.outline;
        list.pop();
        changed();
      }, { className: "chip" }));
      tools.push(button(t("clear"), () => {
        state.editing.outline = [];
        state.editing.arrow = [];
        changed();
      }, { className: "chip" }));
    } else {
      tools.push(button(t("center"), () => {
        Object.assign(state.view, state.context.home);
        loadPhoto(); drawMap();
      }, { className: "chip" }));
    }
    $("tools").replaceChildren(...tools);
  }

  let drag = null;
  const framePoint = (event) => {
    const box = $("frame").getBoundingClientRect();
    return [(event.clientX - box.left) / box.width * 1024, (event.clientY - box.top) / box.height * 1024];
  };
  $("frame").addEventListener("pointerdown", (event) => {
    if (!state.view) return;
    $("frame").setPointerCapture(event.pointerId);
    const start = framePoint(event);
    let corner = -1;
    if (state.editing && state.mode === "corners") {
      // 40 image pixels is at least a 22 px radius on a phone.
      corner = state.editing.outline.findIndex((p) => {
        const [x, y] = toPixel(p);
        return Math.hypot(x - start[0], y - start[1]) < 40;
      });
    }
    drag = { start, corner, moved: false };
  });
  $("frame").addEventListener("pointermove", (event) => {
    if (!drag) return;
    const now = framePoint(event);
    const dx = now[0] - drag.start[0];
    const dy = now[1] - drag.start[1];
    if (Math.hypot(dx, dy) > 12) drag.moved = true;
    if (!drag.moved) return;
    if (drag.corner >= 0) {
      state.editing.outline[drag.corner] = toGeo(now);
      drawMap();
    } else if (!state.editing || state.mode === "move") {
      const shift = `translate(${dx / 10.24}%, ${dy / 10.24}%)`;
      $("photo").style.transform = shift;
      $("overlay").style.transform = shift;
    }
  });
  $("frame").addEventListener("pointercancel", () => {
    drag = null;
    $("photo").style.transform = $("overlay").style.transform = "";
  });
  $("frame").addEventListener("pointerup", (event) => {
    if (!drag) return;
    const { start, corner, moved } = drag;
    drag = null;
    const end = framePoint(event);
    $("overlay").style.transform = "";
    const array = state.editing;
    if (corner >= 0) return void (moved && changed());
    if (moved && (!array || state.mode === "move")) {
      const [lat, lon] = toGeo([512 - (end[0] - start[0]), 512 - (end[1] - start[1])]);
      Object.assign(state.view, { lat, lon });
      // Keep the photo where the finger left it until the new one arrives.
      loadPhoto(); drawMap();
      return;
    }
    if (moved || !array) return;
    if (state.mode === "corners" && array.outline.length < 32) array.outline.push(toGeo(end));
    else if (state.mode === "arrow") {
      if (array.arrow.length >= 2) array.arrow = [];
      array.arrow.push(toGeo(end));
    } else return;
    changed();
  });

  /* The drawing changed: ask the server for direction and roof match. */
  let deriveRun = 0;
  async function changed() {
    const array = state.editing;
    const run = ++deriveRun;
    drawMap();
    try {
      const result = await api("/api/derive", { arrow: array.arrow, outline: array.outline });
      if (run !== deriveRun || state.editing !== array) return;
      state.match = state.surfaces ? result : null;
      if (result.arrow_azimuth !== null)
        array.azimuth = { value: result.arrow_azimuth % 360, source: "derived", basis: "arrow on aerial image" };
      render();
    } catch (error) { fail(error); }
  }

  async function findRoofs() {
    say("");
    $("mapnote").textContent = t("roofBusy");
    try {
      const { lat, lon } = state.view;
      state.surfaces = (await api(`/api/roofs?lat=${lat.toFixed(7)}&lon=${lon.toFixed(7)}`)).surfaces;
      hint();
      await changed();
      if (!state.surfaces.length) say(t("roofNone"));
    } catch (error) {
      hint();
      say(error.code === "roofs" ? t("roofFailed") : `${t("failed")} ${error.message}`);
    }
  }

  /* ---------- arrays ---------- */
  function newArray() {
    let index = 1;
    while (state.arrays.some((a) => a.id === `array-${index}`)) index += 1;
    return {
      id: `array-${index}`, name: `${t("defaultName")} ${index}`, inverter: state.inverters[0].id,
      type: "pitched", azimuth: null, tilt: null, panels: "", wp: "", total: "",
      capacity: null, shade: "unknown", outline: [], arrow: [],
    };
  }
  function capacityOf(array) {
    const panels = number(array.panels);
    const wp = number(array.wp);
    if (panels > 0 && wp > 0)
      return { value: panels * wp, source: "confirmed", basis: `${panels} x ${wp} Wp` };
    const total = number(array.total);
    if (!(total > 0)) return null;
    // An untouched value from the file keeps its recorded source.
    return array.capacity?.value === total ? array.capacity : { value: total, source: "confirmed" };
  }
  function problemWith(array) {
    if (!array.name.trim()) return "needName";
    if (!array.azimuth) return "needDirection";
    if (!array.tilt) return "needTilt";
    if (!capacityOf(array)) return "needPower";
    return null;
  }
  function edit(array) {
    state.editing = { ...array, outline: [...array.outline], arrow: [...array.arrow] };
    state.mode = state.view && !array.outline.length ? "corners" : "move";
    state.match = null;
    say("");
    render();
    if (state.view) hint();
  }
  function setType(array, type) {
    array.type = type;
    // A roof surface says nothing about panels on their own rack or wall.
    if (type === "flat" || type === "vertical") {
      if (array.azimuth?.basis === "3DBAG roof surface") array.azimuth = null;
      if (array.tilt?.basis === "3DBAG roof surface") array.tilt = null;
    }
    if (array.tilt?.source === "estimated") array.tilt = null;
    render();
  }

  function compass(array) {
    const dial = s("svg", { viewBox: "-100 -100 200 200", class: "compass", role: "slider", tabindex: "0",
      "aria-label": t("direction"), "aria-valuemin": 0, "aria-valuemax": 359,
      "aria-valuenow": Math.round(array.azimuth?.value ?? 0) });
    dial.append(s("circle", { r: 96, fill: "#161c2a", stroke: "rgba(255,255,255,.3)" }));
    t("points").forEach((name, index) => {
      const a = index * Math.PI / 4;
      dial.append(s("text", { x: 76 * Math.sin(a), y: -76 * Math.cos(a) + 6, "text-anchor": "middle",
        fill: "#fff", "font-size": index % 2 ? 13 : 18 }, name));
    });
    if (array.azimuth) {
      const g = s("g", { transform: `rotate(${array.azimuth.value})` });
      g.append(s("path", { d: "M0 -58 L14 -28 L4 -32 L4 40 L-4 40 L-4 -32 L-14 -28 Z", fill: "#ffb340" }));
      dial.append(g);
    }
    const set = (value) => {
      array.azimuth = { value: ((value % 360) + 360) % 360, source: "confirmed" };
      array.arrow = [];
    };
    const point = (event) => {
      const box = dial.getBoundingClientRect();
      const x = event.clientX - box.left - box.width / 2;
      const y = event.clientY - box.top - box.height / 2;
      set(Math.round(Math.atan2(x, -y) * 180 / Math.PI));
      render();
    };
    dial.addEventListener("pointerup", point);
    dial.addEventListener("keydown", (event) => {
      const step = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
      if (!step) return;
      event.preventDefault();
      set((array.azimuth?.value ?? 180) + step * (event.shiftKey ? 15 : 1));
      render();
      $("panel").querySelector(".compass").focus();
    });
    return dial;
  }

  function field(label, input, hintText) {
    return h("label", { className: "field" }, h("span", {}, label), input,
      hintText ? h("span", {}, hintText) : null);
  }
  function input(array, key, props) {
    return h("input", { ...props, value: array[key], on: { input: (e) => { array[key] = e.target.value; } } });
  }
  function choices(options, current, pick) {
    return h("div", { className: "choices", role: "group" }, ...options.map(([value, label]) =>
      h("button", { type: "button", className: "choice", "aria-pressed": String(value === current),
        on: { click: () => pick(value) } }, label)));
  }

  function roofCard(array) {
    if (!hasImagery()) return null;
    const card = h("div", { className: "card" }, h("h2", {}, t("roofTitle")),
      button(t("roofFind"), findRoofs));
    if (array.type === "flat" || array.type === "vertical") return null;
    if (state.surfaces && state.match) {
      const surface = state.match.surface;
      if (surface) {
        card.classList.add("suggestion");
        const direction = surface.azimuth_deg === null ? "–"
          : `${fixed(surface.azimuth_deg, 0)}° ${compassName(surface.azimuth_deg)}`;
        card.append(h("p", {}, `${t("roofMatch")}: ${direction} · ${fixed(surface.tilt_deg, 0)}°`),
          button(t("roofUse"), () => {
            const basis = "3DBAG roof surface";
            if (surface.azimuth_deg !== null) {
              array.azimuth = { value: Math.round(surface.azimuth_deg * 10) / 10 % 360, source: "derived", basis };
              array.arrow = [];
            }
            array.tilt = { value: Math.round(surface.tilt_deg), source: "derived", basis };
            render();
          }, { className: "button primary" }));
      } else if (array.outline.length < 3) card.append(h("p", {}, t("roofDraw")));
      else card.append(h("p", {}, t(state.match.match === "ambiguous" ? "roofAmbiguous" : "roofNone")));
    }
    return card;
  }

  function editor() {
    const array = state.editing;
    const azimuth = array.azimuth;
    const tilt = array.tilt;
    const estimate = MOUNTINGS[array.type].estimate;
    const slider = h("input", { type: "range", min: 0, max: 90, step: 1, value: tilt?.value ?? estimate,
      "aria-label": t("tilt") });
    const tiltText = h("p", {}, tilt ? `${fixed(tilt.value, 0)}° ` : t("noTilt"), tilt ? badge(tilt.source) : null);
    slider.addEventListener("input", () => {
      array.tilt = { value: Number(slider.value), source: "confirmed" };
      tiltText.replaceChildren(`${slider.value}° `, badge("confirmed"));
    });
    return [
      field(t("name"), input(array, "name", { type: "text", maxLength: 120 })),
      h("h2", {}, t("mounting")),
      choices(Object.keys(MOUNTINGS).map((k) => [k, t(k)]), array.type, (v) => setType(array, v)),
      roofCard(array),
      h("h2", {}, t("direction")),
      h("p", {}, azimuth ? `${fixed(azimuth.value, 0)}° ${compassName(azimuth.value)} ` : t("noDirection"),
        azimuth ? badge(azimuth.source) : null),
      compass(array),
      azimuth ? button(t("flip"), () => {
        array.arrow.reverse();
        array.azimuth = { ...azimuth, value: (azimuth.value + 180) % 360, source: "confirmed" };
        delete array.azimuth.basis;
        render();
      }) : null,
      h("h2", {}, t("tilt")),
      tiltText, slider,
      button(`${t("estimate")} ${estimate}°`, () => {
        array.tilt = { value: estimate, source: "estimated", basis: "mounting-type estimate, not measured" };
        render();
      }),
      h("h2", {}, t("capacity")),
      field(t("panels"), input(array, "panels", { type: "number", inputMode: "numeric", min: 1 })),
      field(t("wp"), input(array, "wp", { type: "number", inputMode: "numeric", min: 1 })),
      field(t("total"), input(array, "total", { type: "number", inputMode: "numeric", min: 1 }), t("wpHint")),
      state.inverters.length > 1 ? field(t("inverter"), h("select", {
        on: { change: (e) => { array.inverter = e.target.value; } },
      }, ...state.inverters.map((inv, i) =>
        h("option", { value: inv.id, selected: inv.id === array.inverter }, `${t("inverter")} ${i + 1}`)))) : null,
      h("h2", {}, t("shade")),
      choices(["unknown", "none", "some"].map((v) => [v, t(`shade${v}`)]), array.shade,
        (v) => { array.shade = v; render(); }),
      h("p", { className: "secondary" }, t("shadeNote")),
      button(t("cancel"), () => { state.editing = null; say(""); render(); }),
    ];
  }

  function arrayList() {
    const cards = state.arrays.map((array) => h("div", { className: "card" },
      h("h2", {}, array.name),
      h("p", {}, `${fixed(array.azimuth.value, 0)}° ${compassName(array.azimuth.value)} · ${fixed(array.tilt.value, 0)}° · ${fixed(capacityOf(array).value, 0)} Wp`),
      h("div", { className: "row" },
        button(t("edit"), () => edit(array)),
        button(t("remove"), () => {
          state.arrays = state.arrays.filter((a) => a !== array);
          render();
        }, { className: "button danger" }))));
    return [
      h("h1", {}, t("arraysTitle")), h("p", { className: "secondary" }, t("arraysText")),
      ...(cards.length ? cards : [h("p", {}, t("empty"))]),
      state.arrays.length < 16 ? button(t("add"), () => edit(newArray()), { className: "button primary" }) : null,
    ];
  }

  /* ---------- inverters ---------- */
  const wpOn = (id) => state.arrays.filter((a) => a.inverter === id)
    .reduce((sum, a) => sum + capacityOf(a).value, 0);
  function inverterStep() {
    const cards = state.inverters.map((inverter, index) => {
      const check = h("input", { type: "checkbox", checked: inverter.unknown,
        on: { change: (e) => { inverter.unknown = e.target.checked; render(); } } });
      return h("div", { className: "card" },
        h("h2", {}, `${t("inverter")} ${index + 1}`),
        field(t("ac"), h("input", { type: "number", inputMode: "numeric", min: 1, disabled: inverter.unknown,
          value: inverter.unknown ? wpOn(inverter.id) || "" : inverter.ac,
          on: { input: (e) => { inverter.ac = e.target.value; } } })),
        h("label", { className: "check" }, check, t("unknownAc")),
        state.inverters.length > 1 ? button(t("remove"), () => {
          state.inverters.splice(index, 1);
          for (const a of state.arrays) if (a.inverter === inverter.id) a.inverter = state.inverters[0].id;
          render();
        }, { className: "button danger" }) : null);
    });
    return [
      h("h1", {}, t("inverterTitle")), h("p", { className: "secondary" }, t("inverterText")), ...cards,
      state.inverters.length < 8 && state.inverters.length < state.arrays.length ? button(t("addInverter"), () => {
        let n = 1;
        while (state.inverters.some((i) => i.id === `inverter-${n}`)) n += 1;
        state.inverters.push({ id: `inverter-${n}`, ac: "", unknown: false, rating: null });
        render();
      }) : null,
      state.inverters.length > 1 ? h("p", { className: "secondary" }, t("unused")) : null,
      // Which array hangs on which inverter.
      ...(state.inverters.length > 1 ? state.arrays.map((array) => field(array.name, h("select", {
        on: { change: (e) => { array.inverter = e.target.value; render(); } },
      }, ...state.inverters.map((inv, i) =>
        h("option", { value: inv.id, selected: inv.id === array.inverter }, `${t("inverter")} ${i + 1}`))))) : []),
    ];
  }
  function ratingOf(inverter) {
    if (inverter.unknown)
      return { value: wpOn(inverter.id), source: "estimated", basis: "unknown; set to total panel capacity" };
    const value = number(inverter.ac);
    if (!(value > 0)) return null;
    return inverter.rating?.value === value ? inverter.rating : { value, source: "confirmed" };
  }
  const usedInverters = () => state.inverters.filter((i) => state.arrays.some((a) => a.inverter === i.id));

  function draft() {
    return {
      inverters: usedInverters().map((i) => ({ id: i.id, ac_rating_w: ratingOf(i) })),
      arrays: state.arrays.map((a) => ({
        id: a.id, name: a.name.trim(), inverter: a.inverter, mounting: MOUNTINGS[a.type].mounting,
        capacity_wp: capacityOf(a), azimuth_deg: a.azimuth, tilt_deg: a.tilt, shade: a.shade,
      })),
    };
  }

  /* ---------- review ---------- */
  async function loadPreview() {
    state.preview = null;
    state.confirmed = false;
    render();
    try {
      state.preview = (await api("/api/preview", { draft: draft(), date: state.day })).preview || false;
    } catch (error) { fail(error); }
    render();
  }
  function chart(preview) {
    const max = Math.max(100, ...preview.total_w);
    const step = max > 4000 ? 2000 : max > 1500 ? 1000 : max > 600 ? 500 : 100;
    const top = Math.ceil(max / step) * step;
    const x = (i) => 40 + i / preview.hours.length * 312;
    const y = (w) => 200 - w / top * 188;
    const svg = s("svg", { viewBox: "0 0 360 228", class: "chart", role: "img",
      "aria-label": `${t("dayTotal")}: ${fixed(preview.total_kwh)} kWh` });
    for (let w = 0; w <= top; w += step) {
      svg.append(s("line", { x1: 40, x2: 352, y1: y(w), y2: y(w), stroke: "rgba(255,255,255,.12)" }));
      svg.append(s("text", { x: 34, y: y(w) + 4, "text-anchor": "end" }, w >= 1000 ? `${fixed(w / 1000)}k` : w));
    }
    preview.hours.forEach((hour, i) => {
      if (hour % 6 === 0) svg.append(s("text", { x: x(i), y: 220, "text-anchor": "middle" }, `${hour}:00`));
    });
    // Each value is the mean over its hour, so it sits in the middle of it.
    const line = (values, colour, width) => s("polyline", { fill: "none", stroke: colour, "stroke-width": width,
      "stroke-linejoin": "round",
      points: values.map((w, i) => `${x(i + 0.5)},${y(w)}`).join(" ") });
    if (preview.arrays.length > 1)
      preview.arrays.forEach((a, i) => svg.append(line(a.w, COLOURS[i % COLOURS.length], 2)));
    svg.append(line(preview.total_w, "#ffb340", 4));
    return svg;
  }
  const dates = () => {
    const now = new Date();
    const iso = (y, m, d) => `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const year = now.getFullYear();
    const month = (m, d) => new Date(year, m - 1, d).toLocaleDateString(state.lang, { day: "numeric", month: "short" });
    return [[iso(year, now.getMonth() + 1, now.getDate()), t("today")],
      [iso(year, 3, 21), month(3, 21)], [iso(year, 6, 21), month(6, 21)], [iso(year, 12, 21), month(12, 21)]];
  };
  function review() {
    const rows = state.arrays.map((array, index) => {
      const value = (label, quantity, text) => [h("dt", {}, label), h("dd", {}, `${text} `, badge(quantity.source))];
      const capacity = capacityOf(array);
      const yieldOf = state.preview?.arrays?.[index];
      return h("div", { className: "card" },
        h("h2", { className: "legend" }, h("i", { style: `background:${COLOURS[index % COLOURS.length]}` }), array.name),
        h("dl", {},
          ...value(t("direction"), array.azimuth, `${fixed(array.azimuth.value, 0)}° ${compassName(array.azimuth.value)}`),
          ...value(t("tilt").split(" (")[0], array.tilt, `${fixed(array.tilt.value, 0)}°`),
          ...value(t("capacity"), capacity, `${fixed(capacity.value, 0)} Wp`),
          h("dt", {}, t("mounting").replace("?", "")), h("dd", {}, t(array.type)),
          ...(yieldOf ? [h("dt", {}, t("dayTotal")), h("dd", {}, `${fixed(yieldOf.kwh)} kWh`)] : [])));
    });
    const preview = state.preview;
    const inverterRows = usedInverters().map((inverter) => {
      const rating = ratingOf(inverter);
      return h("p", {}, `${t("acTotal")}: ${fixed(rating.value, 0)} W `, badge(rating.source));
    });
    const check = h("input", { type: "checkbox", checked: state.confirmed,
      on: { change: (e) => { state.confirmed = e.target.checked; footer(); } } });
    return [
      h("h1", {}, t("reviewTitle")), h("p", { className: "secondary" }, t("reviewText")),
      choices(dates(), state.day, (day) => { state.day = day; loadPreview(); }),
      preview ? h("div", { className: "card" }, chart(preview),
        h("p", {}, `${t("dayTotal")}: ${fixed(preview.total_kwh)} kWh`),
        preview.clipped_kwh > 0.05 ? h("p", {}, `${t("clipped")}: ${fixed(preview.clipped_kwh)} kWh`) : null)
        : preview === false ? h("p", {}, t("noPreview")) : h("p", {}, "…"),
      ...rows, ...inverterRows,
      preview && preview.assumptions.length ? h("details", { className: "card" }, h("summary", {}, t("assumptions")),
        ...preview.assumptions.map((a) => h("p", { className: "secondary" },
          `${a.subject} · ${a.name}: ${a.value} ${a.unit}`))) : null,
      h("label", { className: "check" }, check, t("confirm")),
    ];
  }

  /* ---------- navigation ---------- */
  function blocker() {
    if (state.step === 1 && !state.arrays.length) return "needArray";
    if (state.step === 2 && !usedInverters().every((i) => ratingOf(i))) return "needAc";
    return null;
  }
  async function next() {
    say("");
    if (state.editing) {
      const problem = problemWith(state.editing);
      if (problem) return say(t(problem));
      const at = state.arrays.findIndex((a) => a.id === state.editing.id);
      if (at < 0) state.arrays.push(state.editing);
      else state.arrays[at] = state.editing;
      state.editing = null;
      return render();
    }
    const problem = blocker();
    if (problem) return say(t(problem));
    if (state.step < 3) {
      state.step += 1;
      if (state.step === 3) return loadPreview();
      return render();
    }
    if (!state.confirmed) return;
    try {
      const result = await api("/api/save", { draft: draft(), base: state.base, confirm: true });
      state.base = result.base;
      state.saved = true;
    } catch (error) { fail(error); }
    render();
  }
  function footer() {
    $("back").textContent = t("back");
    $("back").disabled = state.step === 0 || Boolean(state.editing) || state.saved;
    $("next").textContent = state.editing ? t("done") : state.step === 3 ? t("save") : t("next");
    $("next").disabled = !state.context || state.saved ||
      (state.step === 3 && !state.editing && (!state.confirmed || state.preview === null));
  }
  function render() {
    document.documentElement.lang = state.lang;
    $("language").textContent = t("other");
    $("steps").replaceChildren(...t("steps").map((name, i) =>
      h("li", i === state.step ? { "aria-current": "step" } : {}, `${i + 1}. ${name}`)));
    footer();
    $("message").textContent = state.message;
    if (!state.context) return;
    const showMap = hasImagery() && !state.saved && (state.step === 0 || Boolean(state.editing));
    $("map").hidden = !showMap;
    $("layout").classList.toggle("with-map", showMap);
    if (showMap) {
      const { imagery, roofs, roofs_url: url } = state.context.attribution;
      // 3DBAG asks for this credit with a link to its licence page.
      $("credit").replaceChildren(imagery, ...(state.surfaces
        ? [" · ", h("a", { href: url, target: "_blank", rel: "noreferrer" }, roofs)] : []));
      drawTools(); drawMap(); loadPhoto();
    }
    let content;
    if (state.saved) content = [h("h1", {}, t("savedTitle")),
      h("p", {}, t("saved").replace("{file}", state.context.file)), h("p", { className: "secondary" }, t("savedText"))];
    else if (state.editing) content = editor();
    else if (state.step === 0) content = [h("h1", {}, t("huisTitle")),
      h("p", { className: "secondary" }, t(!state.context.home ? "huisNoHome" : showMap ? "huisText" : "huisNoImage"))];
    else if (state.step === 1) content = arrayList();
    else if (state.step === 2) content = inverterStep();
    else content = review();
    $("panel").replaceChildren(...content.filter(Boolean));
  }

  function fromFile(context) {
    const draft = context.draft;
    if (!draft) {
      state.inverters = [{ id: "inverter-1", ac: "", unknown: false, rating: null }];
      return;
    }
    state.inverters = draft.inverters.map((i) => ({
      id: i.id, ac: i.ac_rating_w.value, unknown: false, rating: i.ac_rating_w }));
    state.arrays = draft.arrays.map((a) => {
      const type = a.mounting === "insulated_back" ? "integrated"
        : a.mounting === "close_mount" ? "pitched" : a.tilt_deg.value >= 80 ? "vertical" : "flat";
      const each = /^(\d+) x (\d+(?:\.\d+)?) Wp$/.exec(a.capacity_wp.basis || "");
      return {
        id: a.id, name: a.name, inverter: a.inverter, type, azimuth: a.azimuth_deg, tilt: a.tilt_deg,
        panels: each ? each[1] : "", wp: each ? each[2] : "", total: each ? "" : a.capacity_wp.value,
        capacity: a.capacity_wp, shade: "unknown", outline: [], arrow: [],
      };
    });
  }

  $("back").addEventListener("click", () => { say(""); state.step -= 1; render(); });
  $("next").addEventListener("click", next);
  $("language").addEventListener("click", () => {
    state.lang = state.lang === "nl" ? "en" : "nl";
    say("");
    render();
    if (state.view) hint();
  });
  state.day = null;
  render();
  api("/api/context").then((context) => {
    state.context = context;
    state.base = context.base;
    state.day = dates()[0][0];
    if (context.imagery) state.view = { ...context.home, span: 50 };
    fromFile(context);
    render();
    if (state.view) hint();
  }).catch(fail);
})();
