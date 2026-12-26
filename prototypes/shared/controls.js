"use strict";
/*
 * Shared controls for the setup wizards (see controls.css). Each builder returns a
 * plain element with the right accessibility role, so a screen reader hears a
 * switch, a choice or a segment instead of an anonymous button.
 */
window.Controls = (() => {
  const el = (tag, attributes = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attributes)) {
      if (value !== null && value !== undefined && value !== false) node.setAttribute(key, value === true ? "" : value);
    }
    node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  };
  const span = (className, ...children) => el("span", { class: className }, ...children);

  /* A row with an on/off switch at its end. */
  function switchRow({ label, icon, checked, onChange }) {
    const row = el("button", { class: `row${icon ? " with-icon" : ""}`, type: "button", role: "switch", "aria-checked": String(!!checked) },
      icon || null, span("grow", label), span("switch", ""));
    row.querySelector(".switch").setAttribute("aria-hidden", "true");
    row.addEventListener("click", () => {
      const on = row.getAttribute("aria-checked") !== "true";
      row.setAttribute("aria-checked", String(on));
      onChange(on);
    });
    return row;
  }

  /* Arrow keys move through a group the way they do in a radio group. */
  function roving(group, items) {
    const select = (index) => { items[(index + items.length) % items.length].focus(); items[(index + items.length) % items.length].click(); };
    group.addEventListener("keydown", (event) => {
      const at = items.indexOf(document.activeElement);
      if (at < 0) return;
      const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      select(at + step);
    });
    const tabbable = () => {
      const chosen = items.find((item) => item.getAttribute("aria-checked") === "true") || items[0];
      items.forEach((item) => { item.tabIndex = item === chosen ? 0 : -1; });
    };
    tabbable();
    return tabbable;
  }

  /* One choice from a list: the chosen row ends in a checkmark. options: [{ value, label, hint }]. */
  function choiceList({ name, options, value, onChange }) {
    const list = el("div", { class: "list", role: "radiogroup", "aria-label": name });
    const rows = options.map((option) => {
      const row = el("button", { class: "row choice", type: "button", role: "radio", "aria-checked": String(option.value === value) },
        span("grow", option.label, option.hint ? el("small", {}, option.hint) : null), span("mark", ""));
      row.lastChild.setAttribute("aria-hidden", "true");
      row.addEventListener("click", () => {
        if (row.getAttribute("aria-checked") === "true") return;
        rows.forEach((other) => other.setAttribute("aria-checked", String(other === row)));
        tabbable();
        onChange(option.value);
      });
      return row;
    });
    const tabbable = roving(list, rows);
    list.append(...rows);
    return list;
  }

  /* A few closely related choices side by side. options: [{ value, label }]. */
  function segmented({ name, options, value, onChange }) {
    const group = el("div", { class: "segmented", role: "radiogroup", "aria-label": name });
    const buttons = options.map((option) => {
      const button = el("button", { type: "button", role: "radio", "aria-checked": String(option.value === value) }, option.label);
      button.addEventListener("click", () => {
        buttons.forEach((other) => other.setAttribute("aria-checked", String(other === button)));
        tabbable();
        onChange(option.value);
      });
      return button;
    });
    const tabbable = roving(group, buttons);
    group.append(...buttons);
    return group;
  }

  /* A row that shows its value and opens the system picker. options: [{ value, label }]. */
  function menuRow({ label, hint, options, value, onChange }) {
    const select = el("select", { "aria-label": label },
      ...options.map((option) => el("option", { value: option.value }, option.label)));
    select.value = value;
    const shown = span("", options.find((option) => option.value === value)?.label || "");
    select.addEventListener("change", () => {
      shown.textContent = select.options[select.selectedIndex].textContent;
      onChange(select.value);
    });
    return el("label", { class: "row" },
      span("grow", label, hint ? el("small", { class: "hint" }, hint) : null), span("menu", shown, el("i", { class: "updown", "aria-hidden": "true" }), select));
  }

  /* A time row: a compact pill that opens two wheels below the row. Always 24-hour, whatever the browser
   * language, and in steps of `step` seconds (the planner works in quarter hours). Returns [row, wheelRow]. */
  function timeRow({ label, value, onChange, step = 900 }) {
    const pad = (n) => String(n).padStart(2, "0"), unit = step / 60, ROW = 36;
    let [hours, minutes] = value.split(":").map(Number);
    const pill = el("button", { class: "time", type: "button", "aria-expanded": "false" }, "");
    const row = el("div", { class: "row" }, span("grow", label), pill);
    const wheelOf = (count, stepBy, name, current, set) => {
      const items = Array.from({ length: Math.floor(count / stepBy) }, (_, i) => i * stepBy);
      const wheel = el("div", { class: "wheel", role: "spinbutton", tabindex: "0", "aria-label": `${label}, ${name}`, "aria-valuemin": "0", "aria-valuemax": String(items[items.length - 1]) },
        ...items.map((n) => el("div", { "aria-hidden": "true" }, pad(n))));
      const settle = () => { wheel.setAttribute("aria-valuenow", String(current())); wheel.setAttribute("aria-valuetext", pad(current())); };
      const go = (n, smooth) => wheel.scrollTo({ top: items.indexOf(n) * ROW, behavior: smooth ? "smooth" : "auto" });
      let timer;
      wheel.addEventListener("scroll", () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          const n = items[Math.max(0, Math.min(items.length - 1, Math.round(wheel.scrollTop / ROW)))];
          if (n !== current()) { set(n); show(true); }
          settle();
        }, 90);
      });
      wheel.addEventListener("click", (event) => {
        const index = [...wheel.children].indexOf(event.target);
        if (index >= 0) go(items[index], true);
      });
      wheel.addEventListener("keydown", (event) => {
        const move = { ArrowUp: -1, ArrowDown: 1 }[event.key];
        if (!move) return;
        event.preventDefault();
        go(items[(items.indexOf(current()) + move + items.length) % items.length], true);
      });
      return { wheel, go, settle };
    };
    const h = wheelOf(24, 1, "hours", () => hours, (n) => { hours = n; });
    const m = wheelOf(60, unit, "minutes", () => minutes, (n) => { minutes = n; });
    const wheelRow = el("div", { class: "row wheel-row" }, el("div", { class: "wheels" }, h.wheel, span("colon", ":"), m.wheel));
    wheelRow.hidden = true;
    const show = (changed) => {
      const text = `${pad(hours)}:${pad(minutes)}`;
      pill.textContent = text;
      pill.setAttribute("aria-label", `${label}, ${text}`);
      if (changed) onChange(text);
    };
    pill.addEventListener("click", () => {
      const open = wheelRow.hidden;
      wheelRow.hidden = !open;
      pill.setAttribute("aria-expanded", String(open));
      if (open) { h.go(hours); m.go(minutes - (minutes % unit)); h.settle(); m.settle(); }
    });
    // Snap an odd stored value to the step, so the pill and the wheel agree.
    minutes = Math.round(minutes / unit) * unit;
    if (minutes >= 60) { minutes = 0; hours = (hours + 1) % 24; }
    show(false);
    return [row, wheelRow];
  }

  // Fritsch-Carlson monotone cubic through the points: it passes through every point.
  function smoothPath(pts) {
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

  return { smoothPath, switchRow, choiceList, segmented, menuRow, timeRow };
})();
