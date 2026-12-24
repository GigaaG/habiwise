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

  const time = (value, onchange) => {
    const input = h("input", { type: "time", step: 900, value: value || "" });
    input.addEventListener("change", () => onchange(input.value || null));
    return input;
  };
  const number = (value, placeholder, onchange) => {
    const input = h("input", { type: "number", inputmode: "decimal", min: 0, step: "any", placeholder, value: value ?? "" });
    input.addEventListener("input", () => onchange(input.value === "" ? null : Number(input.value)));
    return input;
  };

  function render() {
    message.textContent = "";
    const screen = screens[index];
    back.textContent = index ? T.back : "";
    back.hidden = !index || saved;
    $("progress").replaceChildren(...[1, 2, 3].map((n) => h("i", { class: n <= screen.step ? "done" : "" })));
    $("progress").setAttribute("aria-label", fill(T.step, { n: screen.step }));
    next.disabled = false;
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
          row.addEventListener("click", () => { item.enabled = !item.enabled; row.setAttribute("aria-pressed", String(item.enabled)); buildScreens(); });
          return row;
        })), h("p", { class: "hint" }, T.skipText)];
    },
    appliance(screen) {
      const item = draft.appliances[screen.id];
      const name = T.names[screen.id].toLowerCase();
      return [h("h1", {}, fill(T.doneBy, { a: name })), h("p", { class: "secondary" }, T.doneByText),
        h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.by), time(item.finish_by, (v) => { item.finish_by = v; }))),
        h("h1", {}, T.from), h("p", { class: "secondary" }, T.fromText),
        h("div", { class: "list" }, h("label", { class: "row" }, h("span", {}, T.anytime), time(item.start_after, (v) => { item.start_after = v; }))),
        h("h1", {}, T.size), h("p", { class: "secondary" }, T.sizeText),
        h("div", { class: "list" },
          h("label", { class: "row" }, h("span", {}, T.energy), number(item.energy_kwh, fill(T.standard, { v: item.default_energy_kwh }), (v) => { item.energy_kwh = v; })),
          h("label", { class: "row" }, h("span", {}, T.minutes), number(item.duration_minutes, fill(T.standard, { v: item.default_duration_minutes }), (v) => { item.duration_minutes = v; }))),
        h("p", { class: "hint" }, T.unknown + ": " + T.leaveEmpty)];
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
    const W = 360, H = 140, x = (hour) => (hour / 24) * W;
    const peak = Math.max(...preview.curve.map((q) => q.sun_w), 1);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("class", "chart"); svg.setAttribute("role", "img");
    const add = (name, attrs, text) => { const el = document.createElementNS(svg.namespaceURI, name); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); if (text) el.textContent = text; svg.append(el); };
    for (const q of preview.curve) if (q.buy >= 0.35) add("rect", { x: x(q.hour), y: 0, width: W / 96, height: H - 18, fill: "rgba(255,69,58,0.25)" });
    const line = preview.curve.map((q) => `${x(q.hour).toFixed(1)},${(H - 18 - (q.sun_w / peak) * (H - 40)).toFixed(1)}`).join(" ");
    add("polyline", { points: line, fill: "none", stroke: "#ffb340", "stroke-width": 2 });
    preview.runs.forEach((run, row) => {
      const [sh, sm] = run.start.split(":").map(Number), [eh, em] = run.end.split(":").map(Number);
      add("rect", { x: x(sh + sm / 60), y: 8 + row * 12, width: Math.max(x(eh + em / 60) - x(sh + sm / 60), 2), height: 8, rx: 2, fill: "#0a84ff" });
    });
    [0, 6, 12, 18, 24].forEach((hour) => add("text", { x: Math.min(x(hour), W - 14), y: H - 4 }, String(hour)));
    return [svg, h("p", { class: "hint" }, T.sun + " · " + T.price), h("ul", { class: "runs" },
      ...preview.runs.map((run) => h("li", {}, h("b", {}, fill(T.runs, { a: T.names[run.id], s: run.start, e: run.end })), h("br"), h("span", { class: "secondary" }, fill(T.sunShare, { p: Math.round(run.sun_share * 100) })))),
      ...preview.unplaced.map((id) => h("li", {}, h("b", {}, T.names[id]), h("br"), h("span", { class: "secondary" }, T.nothing))))];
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
