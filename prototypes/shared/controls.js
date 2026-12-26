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

  /* The compact time picker. value is "HH:MM". */
  function timeField({ name, value, onChange, step = 900 }) {
    const input = el("input", { class: "time", type: "time", step: String(step), value, "aria-label": name, required: true });
    // A time picker may offer every minute; the planner works in quarter hours.
    const unit = step / 60, pad = (n) => String(n).padStart(2, "0");
    input.addEventListener("change", () => {
      if (!input.value) return;
      const [hours, minutes] = input.value.split(":").map(Number);
      const total = (Math.round((hours * 60 + minutes) / unit) * unit) % 1440;
      input.value = `${pad(Math.floor(total / 60))}:${pad(total % 60)}`;
      onChange(input.value);
    });
    return input;
  }

  return { switchRow, choiceList, segmented, menuRow, timeField };
})();
