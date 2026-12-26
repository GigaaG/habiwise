(function () {
  "use strict";
  var NL = !/^en/i.test(navigator.language || "nl");
  var C = window.Controls;
  var T = NL ? {
    title: "Habiwise", paired: "Je iPhone is gekoppeld", pairedSub: "Je kunt Habiwise nu hier instellen.",
    setup: "Instellen", solar: "Zonnepanelen", solarSub: "Teken je daken en dak-richting", appliances: "Apparaten", appliancesSub: "Wasmachine, droger, vaatwasser en meer",
    studio: "Morning Studio bekijken", needHome: "Stel eerst je thuisadres in: zet household.local.toml in", sources: "Bronnen",
    sourcesNote: "Habiwise vraagt elke bron zo zelden als die toestaat. Een bron die uitvalt, laat de rest gewoon werken.",
    weather: "Weer", news: "Nieuws", radar: "Regenradar", zonneplan: "Zonneplan", growatt: "Growatt zonnepanelen", commute: "Woon-werk", waste: "Afvalkalender",
    ok: "Werkt", starting: "Wordt voor het eerst opgehaald", off: "Staat uit", outside: "Wacht op het ochtendvenster",
    updated: "ververst", ago: "geleden", just: "zojuist", problem: "Lukt nu niet", nodata: "Nog geen actuele gegevens", tryAgain: "Volgende poging over", detail: "Laatste melding",
    missingFile: "Mist het bestand", missingKey: "Mist de sleutel", missingPkg: "Mist het pakket", needLogin: "Eerst inloggen met", where: "Zet die in het bestand .local.env in",
    wherePkg: "Installeer op de computer:", whereFile: "Zet het in de map",
    devices: "Gekoppelde apparaten", thisOne: "Deze telefoon", pairedOn: "gekoppeld", remove: "Verwijder", sure: "Zeker weten?",
    pairAnother: "Nieuw apparaat koppelen", noDevices: "Nog geen gekoppelde apparaten.",
    folder: "Habiwise draait vanuit", offline: "Geen verbinding met Habiwise. Probeer het zo opnieuw.", min: "min", hour: "uur"
  } : {
    title: "Habiwise", paired: "Your iPhone is paired", pairedSub: "You can now set up Habiwise here.",
    setup: "Set up", solar: "Solar panels", solarSub: "Draw your roofs and their direction", appliances: "Appliances", appliancesSub: "Washer, dryer, dishwasher and more",
    studio: "View Morning Studio", needHome: "Set up your home address first: put household.local.toml in", sources: "Sources",
    sourcesNote: "Habiwise asks each source no more often than it allows. A source that fails never stops the others.",
    weather: "Weather", news: "News", radar: "Rain radar", zonneplan: "Zonneplan", growatt: "Growatt solar", commute: "Commute", waste: "Waste calendar",
    ok: "Working", starting: "Fetching for the first time", off: "Off", outside: "Waiting for the morning window",
    updated: "updated", ago: "ago", just: "just now", problem: "Not working right now", nodata: "No current data yet", tryAgain: "Next try in", detail: "Last message",
    missingFile: "Missing the file", missingKey: "Missing the key", missingPkg: "Missing the package", needLogin: "Log in first with", where: "Put it in the file .local.env in",
    wherePkg: "Install on the computer:", whereFile: "Put it in the folder",
    devices: "Paired devices", thisOne: "This phone", pairedOn: "paired", remove: "Remove", sure: "Are you sure?",
    pairAnother: "Pair a new device", noDevices: "No paired devices yet.",
    folder: "Habiwise runs from", offline: "Cannot reach Habiwise. Try again in a moment.", min: "min", hour: "h"
  };
  var h = function (tag, props) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) { if (k === "class") node.className = props[k]; else if (props[k] !== undefined) node.setAttribute(k, props[k]); });
    Array.prototype.slice.call(arguments, 2).forEach(function (c) { if (c !== null && c !== undefined && c !== false) node.append(c); });
    return node;
  };
  var page = document.getElementById("page");

  function call(path, body) {
    return fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" } : { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
  }
  function span(text) { return h("span", {}, text); }
  function age(iso, now) {
    var s = Math.max(0, Math.round((new Date(now) - new Date(iso)) / 1000));
    if (s < 60) return T.just;
    var m = Math.round(s / 60);
    return (m < 90 ? m + " " + T.min : Math.round(m / 60) + " " + T.hour) + " " + T.ago;
  }
  function inTime(iso, now) {
    var m = Math.max(1, Math.round((new Date(iso) - new Date(now)) / 60000));
    return m < 90 ? m + " " + T.min : Math.round(m / 60) + " " + T.hour;
  }
  function where(needs, home) {
    var code = function (t) { return h("code", {}, t); };
    if (needs.kind === "key") return [T.missingKey + " ", code(needs.name), ". " + T.where + " ", code(home), "."];
    if (needs.kind === "file") return [T.missingFile + " ", code(needs.name), ". " + T.whereFile + " ", code(home), "."];
    if (needs.kind === "login") return [T.needLogin + " ", code(needs.name), "."];
    return [T.missingPkg + " ", code(needs.name), ". " + T.wherePkg + " ", code("uv sync --extra radar"), "."];
  }
  function status(source, data) {
    var s = source.state;
    if (s === "ok") return { dot: "ok", text: [T.ok + " · " + T.updated + " " + age(source.lastRun, data.now)] };
    if (s === "problem") {
      var line = [T.problem + " · " + T.tryAgain + " " + inTime(source.next, data.now) + "."];
      return { dot: "problem", text: line, problem: true, extra: source.detail };
    }
    if (s === "setup") return { dot: "setup", text: where(source.needs, data.home) };
    if (s === "nodata") return { dot: "problem", text: [T.nodata + " · " + T.tryAgain + " " + inTime(source.next, data.now) + "."], problem: true };
    if (s === "off") return { dot: "off", text: [T.off] };
    if (s === "outside-window") return { dot: "ok", text: [T.outside] };
    return { dot: "ok", text: [T.starting] };
  }

  function sourceRow(source, data) {
    var info = status(source, data);
    var label = h("span", {}, h("span", { class: "title" }, T[source.id]), h("small", { class: info.problem ? "problem" : "" }, ...info.text),
      info.extra ? h("small", {}, info.extra) : null);
    if (source.state === "setup") {
      // Nothing to switch on until the missing piece is there.
      return h("div", { class: "row with-icon" }, h("i", { class: "dot setup", "aria-hidden": "true" }), h("span", { class: "grow" }, label));
    }
    var row = C.switchRow({ label: label, checked: source.enabled, onChange: function (on) {
      call("/api/sources", { name: source.id, enabled: on }).then(load).catch(function () { load(); });
    } });
    row.prepend(h("i", { class: "dot " + info.dot, "aria-hidden": "true" }));
    return row;
  }

  function deviceRow(device, data) {
    var when = new Date(device.pairedAt).toLocaleDateString(NL ? "nl-NL" : "en-GB", { day: "numeric", month: "short" });
    var row = h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { class: "title" }, device.label || (NL ? "Apparaat" : "Device")),
      h("small", {}, T.pairedOn + " " + when)));
    if (device.id === data.current) row.append(h("span", { class: "tag" }, T.thisOne));
    var button = h("button", { class: "remove", type: "button" }, T.remove);
    var armed = false;
    button.addEventListener("click", function () {
      if (!armed) { armed = true; button.textContent = T.sure; button.classList.add("sure"); setTimeout(function () { armed = false; button.textContent = T.remove; button.classList.remove("sure"); }, 4000); return; }
      call("/api/devices/remove", { id: device.id }).then(function () { if (device.id === data.current) location.reload(); else load(); });
    });
    row.append(button);
    return row;
  }

  function link(title, sub, href, enabled) {
    var row = h("a", { class: "row disclose" + (enabled ? "" : " off"), href: href }, h("span", { class: "grow" }, h("span", { class: "title" }, title), sub ? h("small", {}, sub) : null));
    if (!enabled) row.setAttribute("aria-disabled", "true");
    return row;
  }

  var justPaired = false;
  try { justPaired = sessionStorage.getItem("hwPaired") === "1"; sessionStorage.removeItem("hwPaired"); } catch (e) { /* private mode */ }

  function render(data) {
    var nodes = [h("h1", {}, T.title)];
    if (justPaired) {
      nodes.push(h("div", { class: "banner", role: "status" }, h("i", { class: "check", "aria-hidden": "true" }), h("div", {}, h("b", {}, T.paired), h("span", {}, T.pairedSub))));
      justPaired = false;
    }
    nodes.push(h("h2", {}, T.setup));
    nodes.push(h("div", { class: "list" },
      link(T.solar, T.solarSub, "/setup/solar/", data.wizards.solar),
      link(T.appliances, T.appliancesSub, "/setup/appliances/", data.wizards.appliances),
      link(T.studio, "", "/studio/", true)));
    if (!data.hasHome) nodes.push(h("p", { class: "hint footnote" }, T.needHome + " ", h("code", {}, data.home), "."));
    nodes.push(h("h2", {}, T.sources));
    nodes.push(h("div", { class: "list" }, ...data.sources.map(function (s) { return sourceRow(s, data); })));
    nodes.push(h("p", { class: "hint footnote" }, T.sourcesNote));
    nodes.push(h("h2", {}, T.devices));
    nodes.push(h("div", { class: "list" }, ...(data.devices.length ? data.devices.map(function (d) { return deviceRow(d, data); }) : [h("div", { class: "row" }, T.noDevices)]),
      link(T.pairAnother, "", "/pair", true)));
    nodes.push(h("p", { class: "hint footnote" }, T.folder + " ", h("code", {}, data.home), "."));
    page.replaceChildren(...nodes);
  }

  var timer = null;
  function load() {
    return call("/api/settings").then(render).catch(function () {
      if (!page.children.length) page.replaceChildren(h("p", { class: "hint footnote" }, T.offline));
    });
  }
  load();
  timer = setInterval(function () { if (!document.hidden && !document.querySelector(".remove.sure")) load(); }, 30000);
  void timer;
})();
