"use strict";
(() => {
  const token = location.hash.slice(1);
  const $ = (id) => document.getElementById(id);
  const panel = $("panel"), next = $("next"), back = $("back"), message = $("message"), bar = $("bar");
  const KEY = "habiwise-appliance-draft";
  const NL = (navigator.language || "en").toLowerCase().startsWith("nl");
  const T = window.STRINGS[NL ? "nl" : "en"];
  let rendered = false, context = null, draft = null, screens = [], index = 0, direction = 1, result = null, busy = false, retry = null;

  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  function h(tag, attrs = {}, ...kids) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "class") el.className = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (value !== null && value !== undefined && value !== false) el.setAttribute(key, value);
    }
    el.append(...kids.filter((kid) => kid !== null && kid !== undefined));
    return el;
  }
  const SVG = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}, ...kids) {
    const el = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    el.append(...kids);
    return el;
  }
  const ICONS = {
    // Dishwasher: handle bar and a rack with plates standing in it.
    dishwasher: [["rect", { x: 4, y: 3, width: 20, height: 22, rx: 3 }], ["line", { x1: 9, y1: 7, x2: 19, y2: 7 }], ["line", { x1: 7, y1: 21, x2: 21, y2: 21 }], ["path", { d: "M9 21v-8M14 21v-8M19 21v-8" }]],
    // Washing machine: dial and buttons on top, a round door with water inside.
    washer: [["rect", { x: 4, y: 3, width: 20, height: 22, rx: 3 }], ["line", { x1: 4, y1: 8, x2: 24, y2: 8 }], ["circle", { cx: 8, cy: 5.5, r: 0.7 }], ["circle", { cx: 14, cy: 17, r: 6 }], ["path", { d: "M9.5 17.5c1.5-1.4 3-1.4 4.5 0s3 1.4 4.5 0" }]],
    // Dryer: warm air rising above a body with an empty round door.
    dryer: [["rect", { x: 4, y: 9, width: 20, height: 16, rx: 3 }], ["circle", { cx: 14, cy: 18, r: 4.5 }], ["path", { d: "M9 6c-1-1 1-2 0-3M14 6c-1-1 1-2 0-3M19 6c-1-1 1-2 0-3" }]],
    "robot-vacuum": [["circle", { cx: 14, cy: 14, r: 10 }], ["circle", { cx: 14, cy: 14, r: 3 }], ["path", { d: "M7 6.5 10 9" }]],
  };
  const icon = (id) => svg("svg", { viewBox: "0 0 28 28", class: "icon", "aria-hidden": "true", fill: "none", stroke: "currentColor", "stroke-width": 1.8, "stroke-linecap": "round", "stroke-linejoin": "round" },
    ...ICONS[id].map(([tag, attrs]) => svg(tag, attrs)));

  async function api(path, body) {
    let response;
    try {
      response = await fetch(path, {
        method: body ? "POST" : "GET",
        headers: { "X-Habiwise-Token": token, ...(body && { "Content-Type": "application/json" }) },
        body: body && JSON.stringify(body),
      });
    } catch { throw new Error(T.offline); }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(response.status === 403 ? T.token : response.status === 409 ? T.conflict : data.message || T.failed);
    return data;
  }

  // Times are minutes after midnight; a finish of 1440 or more is the next morning.
  const pad = (n) => String(n).padStart(2, "0");
  const clock = (minutes) => `${pad(Math.floor(minutes / 60) % 24)}:${pad(minutes % 60)}`;
  const parse = (value) => (value ? Number(value.slice(0, 2)) * 60 + Number(value.slice(3)) : null);
  const label = (minutes) => (minutes >= 1440 ? `${T.tomorrow} ${clock(minutes)}` : clock(minutes));
  const finishOf = (item) => parse(item.finish_by) + (item.finish_next_day ? 1440 : 0);
  const setFinish = (item, minutes) => { item.finish_next_day = minutes >= 1440; item.finish_by = clock(minutes); };

  function stepper({ name, value, min, max, step, empty, start, onchange }) {
    const text = h("output", { class: "value", "aria-live": "polite" });
    const less = h("button", { class: "step", type: "button", "aria-label": `${name}: ${T.lessLabel}` }, "−");
    const more = h("button", { class: "step", type: "button", "aria-label": `${name}: ${T.moreLabel}` }, "+");
    const paint = () => {
      text.textContent = value === null ? empty : label(value);
      text.classList.toggle("none", value === null);
      less.disabled = value === null || (!empty && value <= min);
      more.disabled = value !== null && value >= max;
    };
    less.addEventListener("click", () => { value = value - step < min ? (empty ? null : min) : value - step; paint(); onchange(value); });
    more.addEventListener("click", () => { value = value === null ? start : Math.min(value + step, max); paint(); onchange(value); });
    paint();
    return h("span", { class: "stepper", role: "group", "aria-label": name }, less, text, more);
  }
  const decimal = (v) => v.toLocaleString(NL ? "nl-NL" : "en-GB", { maximumFractionDigits: 2 });
  function number(value, placeholder, onchange) {
    const input = h("input", { type: "text", inputmode: "decimal", autocomplete: "off", placeholder, value: value == null ? "" : decimal(value) });
    input.addEventListener("input", () => {
      const parsed = Number(input.value.trim().replace(",", "."));
      onchange(input.value.trim() === "" || !Number.isFinite(parsed) ? null : parsed);
    });
    input.addEventListener("focus", () => setTimeout(() => input.scrollIntoView({ block: "center", behavior: "smooth" }), 250));
    return input;
  }

  const chosen = () => context.order.filter((id) => draft.appliances[id].enabled);
  const buildScreens = () => {
    screens = [{ kind: "apps" }, ...chosen().map((id) => ({ kind: "appliance", id })), { kind: "cooking" }, { kind: "day" }];
  };
  const habitName = (id, habit) => (habit === "day" && id === "robot-vacuum" ? T.habits.dayRobot : T.habits[habit]);
  const habitHint = (habit, [start, finish, nextDay]) => {
    const done = label(parse(finish) + (nextDay ? 1440 : 0));
    if (habit === "any") return fill(T.doneBy, { b: done });
    return start ? (nextDay ? fill(T.startDone, { a: start, b: done }) : fill(T.between, { a: start, b: done })) : fill(T.doneBy, { b: done });
  };
  const applyHabit = (item, [start, finish, nextDay]) => { item.start_after = start; item.finish_by = finish; item.finish_next_day = nextDay; };

  const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify({ base: context.base, draft, index })); } catch { /* private mode */ } };

  function render() {
    message.textContent = ""; retry = null; $("retry").hidden = true;
    const screen = screens[index];
    back.hidden = !index || !!result;
    back.textContent = T.back;
    bar.style.width = `${result ? 100 : ((index + 1) / screens.length) * 100}%`;
    $("progress").setAttribute("aria-label", fill(T.step, { n: index + 1, m: screens.length }));
    next.hidden = !!result;
    next.disabled = screen.kind === "apps" && !chosen().length;
    next.textContent = screen.kind === "day" ? T.save : T.next;
    const content = result ? SCREENS.done() : SCREENS[screen.kind](screen);
    panel.replaceChildren(h("div", { class: `enter ${direction < 0 ? "from-left" : ""}` }, ...content));
    panel.scrollTop = 0;
    const heading = panel.querySelector("h1");
    if (heading && rendered) { heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: true }); }
    rendered = true;
    if (!result) save();
  }

  const SCREENS = {
    apps() {
      return [h("h1", {}, T.apps), h("p", { class: "secondary" }, T.appsText),
        h("div", { class: "list" }, ...context.order.map((id) => {
          const item = draft.appliances[id];
          const row = h("button", { class: "row", type: "button", "aria-pressed": String(item.enabled) },
            icon(id), h("span", { class: "grow" }, T.names[id]), h("span", { class: "check", "aria-hidden": "true" }));
          row.addEventListener("click", () => {
            item.enabled = !item.enabled; row.setAttribute("aria-pressed", String(item.enabled)); buildScreens();
            next.disabled = !chosen().length; message.textContent = chosen().length ? "" : T.needOne; save();
          });
          return row;
        })), h("p", { class: "hint" }, T.skipText)];
    },
    appliance(screen) {
      const id = screen.id, item = draft.appliances[id], habits = context.draft_habits[id];
      const name = T.names[id].toLowerCase();
      const options = h("div", { class: "list", role: "radiogroup" });
      const paint = () => options.replaceChildren(...[...Object.keys(habits), ...(item.habit === "custom" ? ["custom"] : [])].map((habit) => {
        const row = h("button", { class: "row choice", type: "button", role: "radio", "aria-checked": String(item.habit === habit) },
          h("span", { class: "grow" }, habitName(id, habit), h("small", {}, habit === "custom" ? habitHint(habit, [item.start_after, item.finish_by, item.finish_next_day]) : habitHint(habit, habits[habit]))),
          h("span", { class: "check radio", "aria-hidden": "true" }));
        row.addEventListener("click", () => { if (habit !== "custom") { item.habit = habit; applyHabit(item, habits[habit]); paint(); preciseRows(); save(); } });
        return row;
      }));
      const precise = h("details", { class: "precise" }, h("summary", {}, T.precise));
      const preciseRows = () => precise.replaceChildren(h("summary", {}, T.precise), h("div", { class: "list" },
        h("div", { class: "row" }, h("span", { class: "grow" }, T.notBefore), stepper({ name: T.notBefore, value: parse(item.start_after), min: 0, max: 1380, step: 30, empty: T.anytime, start: 480,
          onchange: (v) => { item.start_after = v === null ? null : clock(v); item.habit = "custom"; paint(); save(); } })),
        h("div", { class: "row" }, h("span", { class: "grow" }, T.by), stepper({ name: T.by, value: finishOf(item), min: 360, max: 2160, step: 30, empty: null, start: 1320,
          onchange: (v) => { setFinish(item, v); item.habit = "custom"; paint(); save(); } }))));
      preciseRows();
      const size = h("details", { class: "precise" }, h("summary", {}, T.sizeTitle), h("p", { class: "secondary" }, T.sizeText),
        h("div", { class: "list" },
          h("label", { class: "row" }, h("span", { class: "grow" }, T.energy), number(item.energy_kwh, fill(T.standard, { v: decimal(item.default_energy_kwh) }), (v) => { item.energy_kwh = v; save(); })),
          h("label", { class: "row" }, h("span", { class: "grow" }, T.minutes), number(item.duration_minutes, fill(T.standard, { v: item.default_duration_minutes }), (v) => { item.duration_minutes = v; save(); }))));
      size.open = item.energy_kwh != null || item.duration_minutes != null;
      precise.open = item.habit === "custom";
      paint();
      return [h("h1", {}, fill(T.when, { a: name })), options, precise, size];
    },
    cooking() {
      const cook = () => draft.cooking || (draft.cooking = { start: "17:30", end: "19:30" });
      const toggle = h("button", { class: "row", type: "button", "aria-pressed": String(!!draft.cooking) }, h("span", { class: "grow" }, T.cooks), h("span", { class: "check", "aria-hidden": "true" }));
      const times = h("div", { class: "list" },
        h("div", { class: "row" }, h("span", { class: "grow" }, T.cookFrom), stepper({ name: T.cookFrom, value: parse(cook().start), min: 360, max: 1380, step: 30, empty: null, start: 1050, onchange: (v) => { cook().start = clock(v); save(); } })),
        h("div", { class: "row" }, h("span", { class: "grow" }, T.cookTo), stepper({ name: T.cookTo, value: parse(cook().end), min: 360, max: 1425, step: 30, empty: null, start: 1170, onchange: (v) => { cook().end = clock(v); save(); } })));
      times.hidden = !draft.cooking;
      toggle.addEventListener("click", () => {
        if (draft.cooking) draft.cooking = null; else cook();
        toggle.setAttribute("aria-pressed", String(!!draft.cooking)); times.hidden = !draft.cooking; save();
      });
      const more = h("details", { class: "precise" }, h("summary", {}, T.more2), h("div", { class: "list" },
        h("label", { class: "row" }, h("span", { class: "grow" }, T.fuse),
          number(draft.fuse_amps, fill(T.standard, { v: draft.default_fuse_amps }), (v) => { draft.fuse_amps = v; save(); }))),
        h("p", { class: "hint" }, T.fuseText));
      more.open = draft.fuse_amps != null;
      return [h("h1", {}, T.cooking), h("p", { class: "secondary" }, T.cookingText), h("div", { class: "list" }, toggle), times, more];
    },
    day() {
      const box = h("div", {}, h("p", { class: "secondary" }, T.dayLoading));
      const load = () => {
        box.replaceChildren(h("p", { class: "secondary" }, T.dayLoading));
        api("/api/preview", { draft }).then(({ preview }) => { box.replaceChildren(...dayView(preview)); next.disabled = false; })
          .catch((error) => { message.textContent = error.message; box.replaceChildren(); next.disabled = true; showRetry(load); });
      };
      next.disabled = true; load();
      return [h("h1", {}, T.day), box];
    },
    done() {
      return [h("div", { class: "success", "aria-hidden": "true" }, "✓"), h("h1", { class: "center" }, T.saved),
        h("div", { class: "list" }, ...chosen().map((id) => {
          const item = draft.appliances[id];
          return h("div", { class: "row" }, icon(id), h("span", { class: "grow" }, h("b", {}, T.names[id]), h("small", {}, item.habit === "custom" || item.habit === "any" ? habitHint("custom", [item.start_after, item.finish_by, item.finish_next_day]) : habitName(id, item.habit))));
        })),
        h("p", { class: "secondary" }, T.savedText),
        h("details", { class: "precise" }, h("summary", {}, T.savedWhere),
          h("p", { class: "hint" }, result.previous ? fill(T.savedFile, { f: result.saved, p: result.previous_name }) : fill(T.savedFileNew, { f: result.saved })))];
    },
  };

  function showRetry(action) { retry = action; $("retry").hidden = false; }
  $("retry").addEventListener("click", () => { if (retry) retry(); });

  // Fritsch-Carlson monotone cubic through the points: it passes through every point.
  function monotone(pts) {
    const n = pts.length, dx = [], m = [], t = new Array(n);
    for (let i = 0; i < n - 1; i++) { dx.push(pts[i + 1][0] - pts[i][0]); m.push((pts[i + 1][1] - pts[i][1]) / dx[i]); }
    t[0] = m[0]; t[n - 1] = m[n - 2];
    for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
    for (let i = 0; i < n - 1; i++) {
      if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
      const a = t[i] / m[i], b = t[i + 1] / m[i], r = a * a + b * b;
      if (r > 9) { const k = 3 / Math.sqrt(r); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
    }
    let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
    for (let i = 0; i < n - 1; i++) {
      const h3 = dx[i] / 3;
      d += `C${(pts[i][0] + h3).toFixed(1)},${(pts[i][1] + t[i] * h3).toFixed(1)} ${(pts[i + 1][0] - h3).toFixed(1)},${(pts[i + 1][1] - t[i + 1] * h3).toFixed(1)} ${pts[i + 1][0].toFixed(1)},${pts[i + 1][1].toFixed(1)}`;
    }
    return d;
  }

  function dayView(preview) {
    const compact = matchMedia("(orientation: landscape) and (max-height: 500px)").matches;
    const W = 360, left = 6, right = 354, skyTop = 8, skyH = compact ? 44 : 84, gap = 8, laneH = compact ? 30 : 34;
    const lanes = Math.max(preview.runs.length, 1), laneTop = skyTop + skyH + gap, axisY = laneTop + lanes * laneH + 6, H = axisY + 22;
    const span = Math.max(preview.to_h - preview.from_h, 1), x = (hour) => left + ((hour - preview.from_h) / span) * (right - left);
    const color = (id) => COLORS[context.order.indexOf(id) % COLORS.length];
    const mark = ` (${T.tomorrowMark})`;
    const runText = (run) => (run.start_h >= 24 ? `${T.tomorrowMark} ${run.start}–${run.end}` : run.end_h >= 24 ? `${run.start}–${run.end}${mark}` : fill(T.runs, { s: run.start, e: run.end }));
    const summary = preview.runs.map((run) => `${T.names[run.id]} ${runText(run)}`).join(", ");
    const el = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": `${T.day}. ${summary}` });
    el.append(svg("rect", { x: 0, y: 0, width: W, height: H, rx: 12, fill: "#1c1c1e" }),
      svg("rect", { x: left, y: laneTop, width: right - left, height: lanes * laneH, rx: 6, fill: "rgba(255,255,255,0.05)" }));
    // Expensive hours: the dearest quarter of the known prices, drawn in the sky strip only.
    const prices = preview.curve.map((q) => q.buy).sort((p, q) => p - q), cutoff = prices[Math.floor(prices.length * 0.75)];
    let band = null;
    const closeBand = (to) => { if (band !== null) el.append(svg("rect", { x: x(band), y: skyTop, width: Math.max(x(to) - x(band), 1), height: skyH, fill: "rgba(255,69,58,0.22)" })); band = null; };
    for (const q of preview.curve) { if (q.buy >= cutoff && q.buy > preview.median_buy * 1.05) { if (band === null) band = q.h; } else closeBand(q.h); }
    closeBand(preview.curve[preview.curve.length - 1].h + 0.25);
    // One time axis for both strips: a line every three hours, labelled with the clock.
    for (let hour = Math.ceil(preview.from_h / 3) * 3; hour <= preview.to_h; hour += 3) {
      el.append(svg("line", { x1: x(hour), y1: skyTop, x2: x(hour), y2: axisY - 6, stroke: "rgba(255,255,255,0.12)" }));
      const t = svg("text", { x: x(hour), y: axisY + 10, "text-anchor": x(hour) > W - 16 ? "end" : x(hour) < 16 ? "start" : "middle", class: "tick" }); t.textContent = pad(((hour % 24) + 24) % 24); el.append(t);
    }
    if (preview.from_h < 24 && preview.to_h > 24) {
      el.append(svg("line", { x1: x(24), y1: skyTop, x2: x(24), y2: axisY - 6, stroke: "rgba(255,255,255,0.45)", "stroke-dasharray": "3 3" }));
      const m = svg("text", { x: x(24) + 4, y: skyTop + 11, class: "tick" }); m.textContent = T.tomorrowMark; el.append(m);
    }
    // The sun, drawn only where it is known: one value per hour (the mean of its
    // quarters), joined by a monotone curve that never overshoots a value.
    const peak = Math.max(...preview.curve.map((q) => q.sun_w), 1);
    const hourly = new Map();
    for (const q of preview.curve) if (q.known) { const k = Math.floor(q.h); (hourly.get(k) || hourly.set(k, []).get(k)).push(q.sun_w); }
    const keys = [...hourly.keys()].sort((p, q) => p - q);
    const runs = [];
    for (const k of keys) { const pt = { h: k + 0.5, w: hourly.get(k).reduce((p, q) => p + q, 0) / hourly.get(k).length }; if (runs.length && k - runs[runs.length - 1].k === 1) runs[runs.length - 1].pts.push(pt); else runs.push({ k, pts: [pt] }); runs[runs.length - 1].k = k; }
    const yOf = (w) => skyTop + skyH - 4 - (w / peak) * (skyH - 22);
    for (const run of runs) if (run.pts.length > 1) el.append(svg("path", { d: monotone(run.pts.map((pt) => [x(pt.h), yOf(pt.w)])), fill: "none", stroke: "#ffb340", "stroke-width": 2, "stroke-linejoin": "round" }));
    // Appliances: one lane each on the same axis, named above the bar.
    preview.runs.forEach((run, row) => {
      const y = laneTop + row * laneH, from = x(run.start_h), width = Math.max(x(run.end_h) - from, 3);
      const name = svg("text", { class: "lane", x: Math.min(from, right - 2 - T.names[run.id].length * 7.2), y: y + 13 }); name.textContent = T.names[run.id];
      el.append(name, svg("rect", { x: from, y: y + 18, width, height: 10, rx: 3, fill: color(run.id) }));
    });
    const key = (swatch, text) => h("span", { class: "key" }, h("i", { style: `background:${swatch}` }), text);
    const s = preview.sources;
    const forDay = T.forDay[preview.day] + " ";
    const source = forDay + (s.prices === "stored" ? (s.sun === "stored" ? T.srcStoredBoth : T.srcStoredPrices) : (s.sun === "stored" ? T.srcStoredSun : T.srcExample));
    return [h("p", { class: "secondary" }, source), h("div", { class: "daygrid" }, h("div", {}, el, h("p", { class: "legend" }, key("#ffb340", T.sun), key("rgba(255,69,58,0.55)", T.price))),
      h("ul", { class: "runs" },
        ...preview.runs.map((run) => h("li", {}, h("i", { class: "dot", style: `background:${color(run.id)}` }),
          h("b", {}, T.names[run.id]), " ", runText(run), h("br"),
          h("span", { class: "secondary" }, fill(T.why[run.why], { p: Math.round(run.sun_share * 100) })))),
        ...preview.awaiting.map((id) => h("li", {}, h("i", { class: "dot", style: `background:${color(id)}` }), h("b", {}, T.names[id]), h("br"), h("span", { class: "secondary" }, T.awaiting))),
        ...preview.unplaced.map((id) => h("li", {}, h("i", { class: "dot", style: `background:${color(id)}` }), h("b", {}, T.names[id]), h("br"), h("span", { class: "secondary" }, T.nothing)))))];
  }
  const COLORS = ["#0a84ff", "#30d158", "#bf5af2", "#40c8e0"];

  next.addEventListener("click", async () => {
    if (busy) return;
    const screen = screens[index];
    if (screen.kind !== "day") { direction = 1; index += 1; render(); return; }
    const attempt = async () => {
      busy = true; next.disabled = true; next.textContent = T.saving; message.textContent = ""; $("retry").hidden = true;
      try {
        result = await api("/api/save", { draft, base: context.base, confirm: true });
        try { sessionStorage.removeItem(KEY); } catch { /* ignore */ }
      } catch (error) { message.textContent = error.message; showRetry(attempt); }
      busy = false; if (result) render(); else { next.disabled = false; next.textContent = T.save; }
    };
    await attempt();
  });
  back.addEventListener("click", () => { if (index) { direction = -1; index -= 1; render(); } });

  async function start() {
    $("retry").textContent = T.retry;
    document.documentElement.lang = NL ? "nl" : "en";
    back.textContent = ""; back.hidden = true;
    try { context = await api("/api/context"); } catch (error) {
      panel.replaceChildren(h("p", { class: "message" }, error.message)); next.hidden = true; showRetry(start); return;
    }
    context.draft_habits = context.draft.habits;
    draft = context.draft;
    try {
      const kept = JSON.parse(sessionStorage.getItem(KEY) || "null");
      if (kept && kept.base === context.base) { draft = kept.draft; draft.habits = context.draft.habits; buildScreens(); index = Math.min(kept.index, screens.length - 1); }
    } catch { /* ignore */ }
    if (!screens.length) buildScreens();
    index = Math.min(index, screens.length - 1);
    render();
  }
  start();
})();
