"use strict";
(() => {
  const token = location.hash.slice(1);
  const $ = (id) => document.getElementById(id);
  const panel = $("panel"), next = $("next"), back = $("back"), message = $("message");
  let T = window.STRINGS.en;
  let context = null, draft = null, screens = [], index = 0, saved = false, busy = false;

  const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
  function h(tag, attrs = {}, ...kids) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "class") el.className = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (value !== null && value !== undefined) el.setAttribute(key, value);
    }
    el.append(...kids.filter((kid) => kid !== null));
    return el;
  }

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
    if (!response.ok) {
      throw new Error(response.status === 403 ? T.token : response.status === 409 ? T.conflict : data.message || T.failed);
    }
    return data;
  }

  const chosen = () => context.order.filter((id) => draft.appliances[id].enabled);
  function buildScreens() {
    screens = [{ kind: "apps", step: 1 }, ...chosen().map((id) => ({ kind: "appliance", id, step: 2 })),
      { kind: "cooking", step: 2 }, { kind: "day", step: 3 }];
  }

  // 24-hour clock in every locale: <input type="time"> follows the browser's locale.
  const time = (value, onchange) => {
    const [hh, mm] = value ? value.split(":") : ["", ""];
    const hour = h("select", { "aria-label": "hh" }, h("option", { value: "" }, "--"),
      ...Array.from({ length: 24 }, (_, n) => String(n).padStart(2, "0")).map((v) => h("option", { value: v }, v)));
    const minute = h("select", { "aria-label": "mm" },
      ...["00", "15", "30", "45"].map((v) => h("option", { value: v }, v)));
    hour.value = hh; minute.value = mm || "00";
    const change = () => { onchange(hour.value === "" ? null : `${hour.value}:${minute.value}`); };
    hour.addEventListener("change", change); minute.addEventListener("change", change);
    return h("span", { class: "clock" }, hour, ":", minute);
  };
  // Decimal comma in Dutch; the comma or the point is accepted when typing.
  const decimal = (v) => v.toLocaleString(T === window.STRINGS.nl ? "nl-NL" : "en-GB", { maximumFractionDigits: 2 });
  const number = (value, placeholder, onchange) => {
    const input = h("input", { type: "text", inputmode: "decimal", autocomplete: "off", placeholder, value: value == null ? "" : decimal(value) });
    input.addEventListener("input", () => {
      const parsed = Number(input.value.trim().replace(",", "."));
      onchange(input.value.trim() === "" || !Number.isFinite(parsed) ? null : parsed);
    });
    return input;
  };
  const COLORS = ["#0a84ff", "#30d158", "#bf5af2", "#40c8e0"];

  function render() {
    message.textContent = "";
    const screen = screens[index];
    back.textContent = index ? T.back : "";
    back.hidden = !index || saved;
    $("progress").replaceChildren(...[1, 2, 3].map((n) => h("i", { class: n <= screen.step ? "done" : "" })));
    $("progress").setAttribute("aria-label", fill(T.step, { n: screen.step }));
    next.disabled = screen.kind === "apps" && !chosen().length;
    next.textContent = screen.kind === "day" ? (saved ? "" : T.save) : T.next;
    next.hidden = saved;
    panel.replaceChildren(...SCREENS[screen.kind](screen));
    panel.scrollTop = 0;
  }

  const SCREENS = {
    apps() {
      return [h("h1", {}, T.apps), h("p", { class: "secondary" }, T.appsText),
        h("div", { class: "list" }, ...context.order.map((id) => {
          const item = draft.appliances[id];
          const row = h("button", { class: "row", type: "button", "aria-pressed": String(item.enabled) },
            h("span", {}, T.names[id], h("small", {}, T.hints[id])), h("span", { class: "check", "aria-hidden": "true" }));
          row.addEventListener("click", () => { item.enabled = !item.enabled; row.setAttribute("aria-pressed", String(item.enabled)); buildScreens(); next.disabled = !chosen().length; message.textContent = chosen().length ? "" : T.needOne; });
          return row;
        })), h("p", { class: "hint" }, T.skipText)];
    },
    appliance(screen) {
      const item = draft.appliances[screen.id];
      const name = T.names[screen.id].toLowerCase();
      const precise = h("details", { class: "precise" }, h("summary", {}, T.precise),
        h("p", { class: "secondary" }, T.sizeText),
        h("div", { class: "list" },
          h("label", { class: "row" }, h("span", {}, T.energy), number(item.energy_kwh, fill(T.standard, { v: decimal(item.default_energy_kwh) }), (v) => { item.energy_kwh = v; })),
          h("label", { class: "row" }, h("span", {}, T.minutes), number(item.duration_minutes, fill(T.standard, { v: item.default_duration_minutes }), (v) => { item.duration_minutes = v; }))),
        h("p", { class: "hint" }, T.unknown + ": " + T.leaveEmpty));
      precise.open = item.energy_kwh != null || item.duration_minutes != null;
      return [h("h1", {}, fill(T.doneBy, { a: name })),
        h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.by), time(item.finish_by, (v) => { item.finish_by = v || item.finish_by; }))),
        h("p", { class: "secondary" }, T.from),
        h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.fromLabel), time(item.start_after, (v) => { item.start_after = v; }))),
        h("p", { class: "hint" }, T.fromText), precise];
    },
    cooking() {
      const cook = () => draft.cooking || (draft.cooking = { start: "17:30", end: "19:30" });
      const toggle = h("button", { class: "row", type: "button", "aria-pressed": String(!!draft.cooking) }, h("span", {}, T.cooks), h("span", { class: "check", "aria-hidden": "true" }));
      const times = h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.cookFrom), time(cook().start, (v) => { cook().start = v || "17:30"; })),
        h("label", { class: "row" }, h("span", {}, T.cookTo), time(cook().end, (v) => { cook().end = v || "19:30"; })));
      times.hidden = !draft.cooking;
      toggle.addEventListener("click", () => {
        if (draft.cooking) { draft.cooking = null; } else { cook(); }
        toggle.setAttribute("aria-pressed", String(!!draft.cooking)); times.hidden = !draft.cooking;
      });
      return [h("h1", {}, T.cooking), h("p", { class: "secondary" }, T.cookingText), h("div", { class: "list" }, toggle), times,
        h("h1", {}, T.fuse), h("p", { class: "secondary" }, T.fuseText),
        h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.amps),
          number(draft.fuse_amps, fill(T.standard, { v: draft.default_fuse_amps }), (v) => { draft.fuse_amps = v; })))];
    },
    day() {
      if (saved) return [h("h1", {}, T.saved), h("p", { class: "secondary" }, T.savedText)];
      const box = h("div", {}, h("p", { class: "secondary" }, "…"));
      api("/api/preview", { draft }).then(({ preview }) => box.replaceChildren(...dayView(preview)))
        .catch((error) => { message.textContent = error.message; box.replaceChildren(); next.disabled = true; });
      return [h("h1", {}, T.day), h("p", { class: "secondary" }, T.dayText), box];
    },
  };

  function dayView(preview) {
    const W = 360, H = 150, x = (hour) => (hour / 24) * W, baseY = H - 18;
    const peak = Math.max(...preview.curve.map((q) => q.sun_w), 1);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "chart"); svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", T.day);
    const add = (name, attrs, text) => { const el = document.createElementNS(svg.namespaceURI, name); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); if (text) el.textContent = text; svg.append(el); };
    for (const q of preview.curve) if (q.buy >= 0.35) add("rect", { x: x(q.hour), y: 0, width: W / 96, height: baseY, fill: "rgba(255,69,58,0.25)" });
    const line = preview.curve.map((q) => `${x(q.hour).toFixed(1)},${(baseY - (q.sun_w / peak) * (baseY - 52)).toFixed(1)}`).join(" ");
    add("polyline", { points: line, fill: "none", stroke: "#ffb340", "stroke-width": 2 });
    const color = (id) => COLORS[context.order.indexOf(id) % COLORS.length];
    preview.runs.forEach((run, row) => {
      const [sh, sm] = run.start.split(":").map(Number), [eh, em] = run.end.split(":").map(Number);
      const left = x(sh + sm / 60), width = Math.max(x(eh + em / 60) - left, 2), y = 6 + row * 12;
      add("rect", { x: left, y, width, height: 9, rx: 2, fill: color(run.id) });
      const label = T.names[run.id];
      // Beside the bar, on the side with room, so every bar is named.
      add("text", left + width + 4 + label.length * 5.2 < W ? { x: left + width + 4, y: y + 8 } : { x: left - 4, y: y + 8, "text-anchor": "end" }, label);
    });
    [0, 6, 12, 18, 24].forEach((hour) => add("text", { x: Math.min(x(hour), W - 14), y: H - 4 }, String(hour)));
    const key = (swatch, text) => h("span", { class: "key" }, h("i", { style: `background:${swatch}` }), text);
    return [svg, h("p", { class: "legend" }, key("#ffb340", T.sun), key("rgba(255,69,58,0.55)", T.price)),
      h("ul", { class: "runs" },
        ...preview.runs.map((run) => h("li", {}, h("i", { class: "dot", style: `background:${color(run.id)}` }),
          h("b", {}, fill(T.runs, { a: T.names[run.id], s: run.start, e: run.end })), h("br"),
          h("span", { class: "secondary" }, fill(T.sunShare, { p: Math.round(run.sun_share * 100) })))),
        ...preview.unplaced.map((id) => h("li", {}, h("i", { class: "dot", style: `background:${color(id)}` }), h("b", {}, T.names[id]), h("br"), h("span", { class: "secondary" }, T.nothing))))];
  }

  next.addEventListener("click", async () => {
    if (busy) return;
    const screen = screens[index];
    if (screen.kind === "apps" && !chosen().length) { message.textContent = T.needOne; return; }
    if (screen.kind !== "day") { index += 1; render(); return; }
    busy = true; next.disabled = true; next.textContent = T.saving;
    try {
      await api("/api/save", { draft, base: context.base, confirm: true });
      saved = true;
    } catch (error) { message.textContent = error.message; }
    busy = false; render();
  });
  back.addEventListener("click", () => { if (index) { index -= 1; render(); } });

  (async () => {
    T = window.STRINGS[(navigator.language || "en").toLowerCase().startsWith("nl") ? "nl" : "en"];
    document.documentElement.lang = T === window.STRINGS.nl ? "nl" : "en";
    back.textContent = "";
    try { context = await api("/api/context"); } catch (error) { panel.replaceChildren(h("p", { class: "message" }, error.message)); next.hidden = true; return; }
    draft = context.draft; buildScreens(); render();
  })();
})();
