(function () {
  "use strict";
  var NL = !/^en/i.test(navigator.language || "nl");
  var C = window.Controls;
  var TEXT = {
    nl: {
      title: "Habiwise", paired: "Je iPhone is gekoppeld", pairedSub: "Je kunt Habiwise nu hier instellen.", back: "Terug",
      welcome: "Welkom bij Habiwise", welcomeSub: "Begin met het adres van je huis. Daarna haalt Habiwise zelf het weer, nieuws en de stroomprijzen op.", start: "Stel je huis in",
      myHome: "Mijn huis", homeAddress: "Thuisadres", workRoutines: "Werk en routines", news: "Nieuws", solar: "Zonnepanelen", solarSub: "Daken en dakrichting", appliances: "Apparaten", appliancesSub: "Wasmachine, droger, vaatwasser en meer",
      data: "Gegevens", devices: "Gekoppelde apparaten", studio: "Morning Studio bekijken", noDevices: "Nog geen gekoppelde apparaten.", notSet: "Niet ingesteld", isSet: "Ingesteld", needHomeFirst: "Stel eerst je huis in",
      weather: "Weer", newsSource: "Nieuws", radar: "Regenradar", zonneplan: "Zonneplan", growatt: "Growatt", commute: "Woon-werk", waste: "Afvalkalender", network: "Netwerk",
      sUpdated: "Bijgewerkt", sFirst: "Wordt opgehaald", sNoData: "Nog geen gegevens", sProblem: "Lukt nu niet", sOff: "Uit", sKey: "Sleutel nodig", sFile: "Nog niet ingesteld", sLogin: "Inloggen nodig", sPackage: "Pakket nodig", sHome: "Stel je huis in", sWindow: "Wacht op de ochtend", sWork: "Werkadres nodig",
      today: "vandaag", useSource: "Gebruik deze bron", about: "Wat is dit?", howOften: "Hoe vaak", steps: "Zo zet je het aan", status: "Status",
      noDataLong: "Habiwise heeft nog geen actuele gegevens van deze bron.", problemLong: "Het ophalen lukt nu niet.", offLong: "Deze bron staat uit. Er worden geen gegevens opgehaald.", firstLong: "Habiwise haalt deze bron voor het eerst op.", windowLong: "Woon-werkadvies wordt alleen opgehaald in het ochtendvenster van je routines.",
      "rate-limited": "De bron vroeg om rustig aan te doen.", "key-rejected": "De bron accepteert de sleutel of het account niet. Controleer die op de computer.", unreachable: "De bron is nu niet bereikbaar. Dat gaat meestal vanzelf over.", other: "Er ging iets mis bij het ophalen. De rest van Habiwise werkt gewoon door.",
      min: "min", hour: "uur", nextTry: "Volgende poging over", sources: "bronnen", addDayOff: "Voeg vrije dag toe", look: "Zoek adres", keep: "Bewaar dit adres", lookResult: "Gevonden", unpairNow: "Koppel los", gone: "Het apparaat is losgekoppeld.",
      "about.weather": "Verwachting van Open-Meteo voor jouw adres, omgerekend naar jouw dag.", "every.weather": "Elke 15 minuten.",
      "about.news": "Koppen en links van de nieuwsbronnen die je kiest. Foto's en inleidingen blijven uit.", "every.news": "Elke 30 minuten per bron.",
      "about.radar": "Regenradar van het KNMI voor de komende twee uur.", "every.radar": "Elke 5 minuten.",
      "about.zonneplan": "Stroomprijzen en je slimme meter via je Zonneplan-account.", "every.zonneplan": "Zo vaak als Zonneplan toestaat, ongeveer elke 5 minuten.",
      "about.growatt": "Wat je zonnepanelen werkelijk opwekken, uit je Growatt-account. Alleen lezen.", "every.growatt": "Elke 15 minuten.",
      "about.commute": "Reistijd en verkeer onderweg naar je werk. Elke keer worden er betaalde routeverzoeken gedaan, daarom staat dit standaard uit.", "every.commute": "Elke 10 minuten, alleen in het ochtendvenster van je routines.",
      "about.waste": "De ophaaldagen van HVC voor jouw adres. Habiwise vraagt dit hooguit twee keer per dag.", "every.waste": "Twee keer per dag.",
      "about.network": "Habiwise kijkt elke 6 uur of je internet werkt, snel is en stabiel blijft. Het bekijkt geen verkeer van je netwerk en toont in Studio alleen iets bij een probleem.", "every.network": "Elke 6 uur.",
      sAllGood: "Alles in orde", sPartial: "Niet alles gemeten", problemOne: "1 probleem", problemMany: " problemen", measuredTo: "Meet naar", measuredNote: "Dit zijn de enige adressen waar Habiwise naartoe meet.", problemsTitle: "Wat Habiwise ziet", unknownNote: "Een controle kon niet worden uitgevoerd. Dat telt niet als in orde.",
      "net.internet-unreachable": "Geen internet", "net.dns-failing": "Websites worden niet gevonden", "net.latency-high": "Internet is traag", "net.connections-unstable": "Het netwerk is onrustig",
      "act.internet-unreachable": "Controleer de modem en de kabel.", "act.dns-failing": "Internet werkt wel. Probeer de router opnieuw te starten.", "act.latency-high": "Verbindingen starten traag. Kijk of iemand veel downloadt of het wifi-signaal zwak is.", "act.connections-unstable": "Veel verbindingen mislukken. Controleer wifi en kabels.",
      sOffline: "Wacht op internet", offlineLong: "Er is nu geen internet. Dit herstelt vanzelf zodra het internet terug is.", problemsHead: "Probleem", host_cf: "Cloudflare", host_gg: "Google",
      "net.unknown.reachability": "bereikbaarheid", "net.unknown.latency": "snelheid", "net.unknown.connect_failures": "stabiliteit", "net.unknown.dns": "namen opzoeken",
      stepFile: "Open de map van Habiwise op de computer waar Habiwise draait en maak dit bestand:", stepKeyOpen: "Open op de computer waar Habiwise draait het bestand .local.env in de map van Habiwise.", stepKeyAdd: "Voeg een regel toe met je eigen sleutel:", stepKeyDone: "Binnen een minuut pakt Habiwise het zelf op. De sleutel gaat nooit via je telefoon.", stepPkg: "Installeer het ontbrekende pakket op de computer:",
      stepLogin1: "Open een terminal op de computer waar Habiwise draait, in de map .habiwise in je gebruikersmap.", stepLogin2: "Voer dit uit en vul de code in die Zonneplan per e-mail stuurt:", stepLoginWhy: "Inloggen gaat bewust niet via je telefoon: de verbinding is niet versleuteld.",
      toHome: "Stel je huis in", toWork: "Stel je werkadres in", toNews: "Kies je nieuwsbronnen",
      postal: "Postcode", number: "Huisnummer", addition: "Toevoeging", optional: "Geen", find: "Zoek adres", saving: "Even zoeken…", saved: "Bewaard", found: "Gevonden",
      homeLead: "Habiwise zoekt het adres op bij de Basisregistratie Adressen en bewaart het alleen op je eigen computer.",
      eAddress: "Controleer de postcode en het huisnummer.", "e.not-found": "Dit adres is niet gevonden. Controleer de postcode en het huisnummer.", "e.lookup": "Het opzoeken lukt nu niet. Probeer het zo opnieuw.", "e.no-home": "Stel eerst je thuisadres in.", "e.refused": "Dit kan zo niet bewaard worden. Controleer de tijden.", "e.invalid": "Controleer je invoer.", "e.unwritable": "Habiwise kan het bestand niet bewaren.", "e.unreadable": "Habiwise kan het bestand niet lezen.", eNet: "Geen verbinding met Habiwise.",
      work: "Werkadres", workDays: "Werkdagen", commuteWindow: "Woon-werkadvies", from: "Vanaf", until: "Tot", windowNote: "Tussen deze tijden zoekt Habiwise de reistijd op en toont Studio woon-werkadvies.", daysOffTitle: "Vrije dagen", daysOffNote: "Feestdagen worden zelf herkend. Voeg verlof of een brugdag toe.", add: "Voeg toe", remove: "Verwijder", save: "Bewaar", workSet: "Werkadres ingesteld",
      days: ["ma", "di", "wo", "do", "vr", "za", "zo"], dayKeys: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], noDaysOff: "Geen vrije dagen gepland.",
      newsLead: "Kies welke nieuwsbronnen in Morning Studio verschijnen. Habiwise toont koppen en links, geen foto's of inleidingen.", custom: "Eigen bron",
      device: "Apparaat", pairedOn: "Gekoppeld op", thisPhone: "Deze telefoon", unpair: "Koppel dit apparaat los", sure: "Weet je het zeker?", unpairNote: "Het apparaat kan Habiwise daarna niet meer openen, tot het opnieuw gekoppeld is.", unpairSelf: "Dit is de telefoon waar je nu mee werkt. Je moet daarna opnieuw koppelen met een code van het scherm.", cancel: "Annuleer", pairAnother: "Nieuw apparaat koppelen", offline: "Geen verbinding met Habiwise. Probeer het zo opnieuw.", days_: "dagen"
    },
    en: {
      title: "Habiwise", paired: "Your iPhone is paired", pairedSub: "You can now set up Habiwise here.", back: "Back",
      welcome: "Welcome to Habiwise", welcomeSub: "Start with your home address. Habiwise then fetches the weather, news and electricity prices by itself.", start: "Set up your home",
      myHome: "My home", homeAddress: "Home address", workRoutines: "Work and routines", news: "News", solar: "Solar panels", solarSub: "Roofs and their direction", appliances: "Appliances", appliancesSub: "Washer, dryer, dishwasher and more",
      data: "Data", devices: "Paired devices", studio: "View Morning Studio", noDevices: "No paired devices yet.", notSet: "Not set", isSet: "Set", needHomeFirst: "Set up your home first",
      weather: "Weather", newsSource: "News", radar: "Rain radar", zonneplan: "Zonneplan", growatt: "Growatt", commute: "Commute", waste: "Waste calendar", network: "Network",
      sUpdated: "Updated", sFirst: "Fetching", sNoData: "No data yet", sProblem: "Not working now", sOff: "Off", sKey: "Key needed", sFile: "Not set up", sLogin: "Login needed", sPackage: "Package needed", sHome: "Set up your home", sWindow: "Waiting for the morning", sWork: "Work address needed",
      today: "today", useSource: "Use this source", about: "What is this?", howOften: "How often", steps: "How to turn it on", status: "Status",
      noDataLong: "Habiwise has no current data from this source yet.", problemLong: "Fetching does not work right now.", offLong: "This source is off. Nothing is fetched.", firstLong: "Habiwise is fetching this source for the first time.", windowLong: "Commute advice is only fetched in the morning window of your routines.",
      "rate-limited": "The source asked to slow down.", "key-rejected": "The source does not accept the key or account. Check it on the computer.", unreachable: "The source cannot be reached right now. That usually passes by itself.", other: "Something went wrong while fetching. The rest of Habiwise keeps working.",
      min: "min", hour: "h", nextTry: "Next attempt in", sources: "sources", addDayOff: "Add a day off", look: "Look up address", keep: "Save this address", lookResult: "Found", unpairNow: "Unpair", gone: "The device was unpaired.",
      "about.weather": "The Open-Meteo forecast for your address, turned into your day.", "every.weather": "Every 15 minutes.",
      "about.news": "Headlines and links from the news sources you choose. Photos and introductions stay off.", "every.news": "Every 30 minutes per source.",
      "about.radar": "KNMI rain radar for the next two hours.", "every.radar": "Every 5 minutes.",
      "about.zonneplan": "Electricity prices and your smart meter through your Zonneplan account.", "every.zonneplan": "As often as Zonneplan allows, about every 5 minutes.",
      "about.growatt": "What your solar panels actually produce, from your Growatt account. Read only.", "every.growatt": "Every 15 minutes.",
      "about.commute": "Travel time and traffic on the way to work. Each fetch makes paid route requests, so this is off by default.", "every.commute": "Every 10 minutes, only in the morning window of your routines.",
      "about.waste": "HVC collection days for your address. Habiwise asks at most twice a day.", "every.waste": "Twice a day.",
      "about.network": "Habiwise checks every 6 hours that your internet works, is fast and stays stable. It looks at no traffic from your network and only shows something in Studio when there is a problem.", "every.network": "Every 6 hours.",
      sAllGood: "All good", sPartial: "Not everything measured", problemOne: "1 problem", problemMany: " problems", measuredTo: "Measures to", measuredNote: "These are the only addresses Habiwise measures to.", problemsTitle: "What Habiwise sees", unknownNote: "A check could not run. That does not count as fine.",
      "net.internet-unreachable": "No internet", "net.dns-failing": "Websites are not found", "net.latency-high": "Internet is slow", "net.connections-unstable": "The network is unsteady",
      "act.internet-unreachable": "Check the modem and the cable.", "act.dns-failing": "The internet works. Try restarting the router.", "act.latency-high": "Connections are slow to start. Check for heavy downloads or a weak Wi-Fi signal.", "act.connections-unstable": "Many connections fail. Check Wi-Fi and cables.",
      sOffline: "Waiting for internet", offlineLong: "There is no internet right now. This recovers by itself once the internet is back.", problemsHead: "Problem", host_cf: "Cloudflare", host_gg: "Google",
      "net.unknown.reachability": "reachability", "net.unknown.latency": "speed", "net.unknown.connect_failures": "stability", "net.unknown.dns": "name lookups",
      stepFile: "Open Habiwise's folder on the computer where Habiwise runs and create this file:", stepKeyOpen: "On the computer where Habiwise runs, open the file .local.env in Habiwise's folder.", stepKeyAdd: "Add a line with your own key:", stepKeyDone: "Habiwise picks it up within a minute. The key never travels through your phone.", stepPkg: "Install the missing package on the computer:",
      stepLogin1: "Open a terminal on the computer where Habiwise runs, in the .habiwise folder in your user folder.", stepLogin2: "Run this and enter the code Zonneplan emails you:", stepLoginWhy: "Logging in deliberately does not happen on your phone: the connection is not encrypted.",
      toHome: "Set up your home", toWork: "Set up your work address", toNews: "Choose your news sources",
      postal: "Postcode", number: "House number", addition: "Addition", optional: "None", find: "Look up and save", saving: "Looking up…", saved: "Saved", found: "Found",
      homeLead: "Habiwise looks the address up in the national address register and keeps it only on your own computer.",
      eAddress: "Check the postcode and house number.", "e.not-found": "This address was not found. Check the postcode and house number.", "e.lookup": "The lookup does not work right now. Try again in a moment.", "e.no-home": "Set up your home address first.", "e.refused": "This cannot be saved like that. Check the times.", "e.invalid": "Check your input.", "e.unwritable": "Habiwise cannot save the file.", "e.unreadable": "Habiwise cannot read the file.", eNet: "Cannot reach Habiwise.",
      work: "Work address", workDays: "Work days", commuteWindow: "Commute advice", from: "From", until: "Until", windowNote: "Between these times Habiwise looks up travel time and Studio shows commute advice.", daysOffTitle: "Days off", daysOffNote: "Public holidays are recognised by themselves. Add leave or a bridge day.", add: "Add", remove: "Remove", save: "Save", workSet: "Work address set",
      days: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], dayKeys: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], noDaysOff: "No days off planned.",
      newsLead: "Choose which news sources appear in Morning Studio. Habiwise shows headlines and links, no photos or introductions.", custom: "Own source",
      device: "Device", pairedOn: "Paired on", thisPhone: "This phone", unpair: "Unpair this device", sure: "Are you sure?", unpairNote: "The device can no longer open Habiwise until it is paired again.", unpairSelf: "This is the phone you are using now. You will have to pair again with a code from the screen.", cancel: "Cancel", pairAnother: "Pair a new device", offline: "Cannot reach Habiwise. Try again in a moment.", days_: "days"
    }
  };
  var T = NL ? TEXT.nl : TEXT.en;
  var page = document.getElementById("page");
  var model = null;

  function h(tag, props) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "class") node.className = props[k];
      else if (k === "text") node.textContent = props[k];
      else if (props[k] !== undefined && props[k] !== null && props[k] !== false) node.setAttribute(k, props[k] === true ? "" : props[k]);
    });
    Array.prototype.slice.call(arguments, 2).forEach(function (child) {
      if (child !== null && child !== undefined && child !== false) node.append(child);
    });
    return node;
  }
  function code(text) { return h("code", { text: text }); }
  function call(path, body) {
    var options = body === undefined ? { credentials: "same-origin" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" };
    return fetch(path, options).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) { var e = new Error(data.error || String(r.status)); e.code = data.error || "net"; throw e; }
        return data;
      });
    });
  }
  function load() {
    return Promise.all([call("/api/settings"), call("/api/config")]).then(function (r) { model = { s: r[0], c: r[1] }; return model; });
  }

  // ---- small pieces ---------------------------------------------------------
  function row(title, value, href, sub) {
    var el = h(href ? "a" : "div", { class: "row" + (href ? " disclose" : ""), href: href },
      h("span", { class: "grow" }, h("span", { class: "title", text: title }), sub ? h("small", { text: sub }) : null),
      value ? h("span", { class: "value", text: value }) : null);
    return el;
  }
  function list() { return h.apply(null, ["div", { class: "list" }].concat(Array.prototype.slice.call(arguments))); }
  function heading(text) { return h("h2", { text: text }); }
  function note(text) { return h("p", { class: "hint footnote", text: text }); }
  function nav(title, back) {
    return [h("a", { class: "nav-back glass", href: back || "#/", "aria-label": T.back }, T.back), h("h1", { class: "sub", text: title })];
  }
  function message() { return h("p", { class: "hint footnote", role: "status", "aria-live": "polite" }); }
  function errText(e) { return e.code === "address" ? T.eAddress : T["e." + e.code] || T.eNet; }
  function say(node, text, error) { node.textContent = text; node.classList.toggle("error", !!error); }
  function clock(iso) { return new Date(iso).toLocaleTimeString(NL ? "nl-NL" : "en-GB", { hour: "2-digit", minute: "2-digit" }); }
  function inTime(iso, now) {
    var m = Math.max(1, Math.round((new Date(iso) - new Date(now)) / 60000));
    return m < 90 ? m + " " + T.min : Math.round(m / 60) + " " + T.hour;
  }
  function addressText(a) {
    if (!a) return null;
    return (a.postal_code || "").replace(/^(\d{4})([A-Z]{2})$/, "$1 $2") + " " + a.house_number + (a.house_letter || "") + (a.house_number_addition ? "-" + a.house_number_addition : "");
  }
  function shortAddress(a) {
    if (!a || a.invalid) return T.notSet;
    return a.label ? a.label.split(",")[0] : T.isSet;
  }
  function textRow(label, props, onInput) {
    var input = h("input", props);
    if (onInput) input.addEventListener("input", onInput);
    return { row: h("label", { class: "row" }, h("span", { text: label }), input), input: input };
  }
  function primary(label) { return h("button", { class: "primary", type: "button", text: label }); }
  function name(id) { return T[id === "news" ? "newsSource" : id]; }

  // ---- source status --------------------------------------------------------
  function brief(src, now) {
    switch (src.state) {
      case "ok":
        if (src.network) {
          var n = src.network.problems.length;
          if (n) return n === 1 ? T.problemOne : n + T.problemMany;
          if (src.network.unknown.length) return T.sPartial;
          return T.sAllGood + " · " + clock(src.lastRun);
        }
        return T.sUpdated + " " + clock(src.lastRun);
      case "offline": return T.sOffline;
      case "nodata": return T.sNoData;
      case "problem": return T.sProblem;
      case "off": return T.sOff;
      case "outside-window": return T.sWindow;
      case "setup":
        if (!model.s.hasHome) return T.sHome;
        if (src.needs.kind === "key") return T.sKey;
        if (src.needs.kind === "login") return T.sLogin;
        if (src.needs.kind === "package") return T.sPackage;
        return src.id === "commute" ? T.sWork : T.sFile;
      default: return T.sFirst;
    }
  }
  function dot(src) {
    // Only what needs attention gets a mark; a working source stays quiet.
    return src.state === "problem" || (src.network && src.network.problems.length) ? h("i", { class: "dot problem", "aria-hidden": "true" }) : null;
  }

  // ---- pages ----------------------------------------------------------------
  var justPaired = false;
  try { justPaired = sessionStorage.getItem("hwPaired") === "1"; sessionStorage.removeItem("hwPaired"); } catch (e) { /* private mode */ }

  function main() {
    var s = model.s, c = model.c, nodes = [h("h1", { text: T.title })];
    if (justPaired) {
      nodes.push(h("div", { class: "banner", role: "status" }, h("i", { class: "check", "aria-hidden": "true" }), h("div", {}, h("b", { text: T.paired }), h("span", { text: T.pairedSub }))));
      justPaired = false;
    }
    if (!s.hasHome) {
      var go = primary(T.start);
      go.addEventListener("click", function () { location.hash = "#/home"; });
      nodes.push(h("div", { class: "welcome" }, h("h2", { text: T.welcome }), h("p", { text: T.welcomeSub }), go));
    } else {
      var feeds = c.feeds.filter(function (f) { return f.enabled; }).length;
      var routines = c.routines;
      var summary = routines.workdays.length ? routines.workdays.map(function (d) { return T.days[T.dayKeys.indexOf(d)]; }).join(" ") : "";
      nodes.push(heading(T.myHome));
      nodes.push(list(
        row(T.homeAddress, shortAddress(c.home), "#/home"),
        row(T.workRoutines, c.work && c.work.label ? c.work.label.split(",")[0] : summary || T.notSet, "#/work"),
        row(T.news, feeds ? (feeds === 1 ? c.feeds.filter(function (f) { return f.enabled; })[0].name : feeds + " " + T.sources) : T.notSet, "#/news"),
        row(T.solar, "", "/setup/solar/", T.solarSub),
        row(T.appliances, "", "/setup/appliances/", T.appliancesSub)));
      nodes.push(heading(T.data));
      nodes.push(list.apply(null, s.sources.map(function (src) {
        var item = row(name(src.id), brief(src, s.now), "#/source/" + src.id);
        var mark = dot(src);
        if (mark) { item.prepend(mark); item.classList.add("with-dot"); }
        return item;
      })));
    }
    nodes.push(heading(T.devices));
    var rows = s.devices.length ? s.devices.map(function (d) {
      var item = row(d.label || T.device, d.id === s.current ? T.thisPhone : "", "#/device/" + d.id, T.pairedOn + " " + new Date(d.pairedAt).toLocaleDateString(NL ? "nl-NL" : "en-GB", { day: "numeric", month: "short" }));
      return item;
    }) : [h("div", { class: "row", text: T.noDevices })];
    nodes.push(list.apply(null, rows.concat([row(T.pairAnother, "", "/pair")])));
    nodes.push(list(row(T.studio, "", "/studio/")));
    render(nodes);
  }

  function sourcePage(id) {
    var s = model.s, src = s.sources.filter(function (x) { return x.id === id; })[0];
    if (!src) return location.replace("#/");
    var nodes = nav(name(id));
    var longText = { off: T.offLong, starting: T.firstLong, "outside-window": T.windowLong, offline: T.offlineLong }[src.state] || "";
    var wait = src.next ? " " + T.nextTry + " " + inTime(src.next, s.now) + "." : "";
    if (src.state === "problem") longText = T.problemLong + " " + (T[src.reason] || T.other) + wait;
    if (src.state === "nodata") longText = T.noDataLong + wait;
    var net = src.network && src.state !== "setup" && src.state !== "off" ? src.network : null;
    var seen = net ? net.problems : [];
    if (seen.length) {
      // The problem and what to do about it come first, in the words Morning Studio uses.
      nodes.push(heading(T.problemsHead));
      nodes.push(list.apply(null, seen.map(function (k) {
        return h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { class: "title", text: T["net." + k] || k }), h("small", { text: T["act." + k] || "" })), h("i", { class: "dot problem", "aria-hidden": "true" }));
      })));
    } else {
    nodes.push(heading(T.status));
    nodes.push(list(h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { class: "title", text: brief(src, s.now) }), longText && src.state !== "setup" ? h("small", { text: longText }) : null), dot(src))));
    }
    if (src.state !== "setup") {
      nodes.push(list(C.switchRow({ label: T.useSource, checked: src.enabled, onChange: function (on) {
        call("/api/sources", { name: id, enabled: on }).then(load).then(function () { route(); }).catch(function () { load().then(route); });
      } })));
    } else {
      nodes.push(heading(T.steps));
      nodes.push(setupSteps(src, s));
    }
    if (net) {
      var unknown = net.unknown.map(function (k) { return T["net.unknown." + k] || k; });
      if (unknown.length) nodes.push(list(h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { class: "title", text: unknown.join(", ") }), h("small", { text: T.unknownNote })))));
      var named = { "one.one.one.one": T.host_cf, "dns.google": T.host_gg };
      nodes.push(heading(T.measuredTo));
      nodes.push(list(h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { class: "title", text: net.targets.map(function (t) { return named[t] ? named[t] + " (" + t + ")" : t; }).join(", ") }), h("small", { text: T.measuredNote })))));
    }
    nodes.push(heading(T.about));
    nodes.push(list(h("div", { class: "row" }, h("span", { class: "grow" }, h("span", { text: T["about." + id] }), h("small", { text: T.howOften + ": " + T["every." + id] })))));
    render(nodes);
  }

  function setupSteps(src, s) {
    var needs = src.needs, steps = [];
    if (!s.hasHome) return list(row(T.toHome, "", "#/home"));
    if (src.id === "news") return list(row(T.toNews, "", "#/news"));
    if (needs.kind === "address") return list(row(T.toHome, "", "#/home"));
    if (src.id === "commute" && needs.kind === "file") return list(row(T.toWork, "", "#/work"));
    if (needs.kind === "key") {
      steps = [h("li", { text: T.stepKeyOpen }), h("li", {}, T.stepKeyAdd, h("br"), code(needs.name + "=…")), h("li", { text: T.stepKeyDone })];
    } else if (needs.kind === "login") {
      steps = [h("li", { text: T.stepLogin1 }), h("li", {}, T.stepLogin2, h("br"), code(needs.name + ' --installation-name "Habiwise"')), h("li", { text: T.stepLoginWhy })];
    } else if (needs.kind === "package") {
      steps = [h("li", {}, T.stepPkg, h("br"), code("uv sync --locked --extra radar"))];
    } else {
      steps = [h("li", {}, T.stepFile, h("br"), code(needs.name))];
    }
    return h("div", { class: "list" }, h("ol", { class: "steps" }, ...steps));
  }

  // One look-up flow for both addresses: look up, read what was found, then save.
  function addressBlock(endpoint, prefill, savedLabel, onSaved) {
    prefill = prefill && !prefill.invalid ? prefill : null;
    var postal = textRow(T.postal, { type: "text", autocomplete: "off", autocapitalize: "characters", maxlength: "7", placeholder: "1234 AB", value: prefill ? prefill.postal_code : "" });
    var number = textRow(T.number, { type: "text", inputmode: "numeric", autocomplete: "off", maxlength: "5", placeholder: "12", value: prefill && prefill.house_number ? String(prefill.house_number) : "" });
    var extra = textRow(T.addition, { type: "text", autocomplete: "off", maxlength: "6", placeholder: T.optional, value: prefill ? (prefill.house_letter || prefill.house_number_addition || "") : "" });
    var msg = message(), found = h("div", { class: "found", hidden: true }), go = primary(T.look), keep = primary(T.keep);
    keep.hidden = true;
    if (savedLabel) say(msg, savedLabel);
    function fields() {
      var add = extra.input.value.trim(), letter = /^[A-Za-z]$/.test(add);
      return { postal_code: postal.input.value, house_number: number.input.value, house_letter: letter ? add : "", house_number_addition: letter ? "" : add };
    }
    function reset() { keep.hidden = true; found.hidden = true; go.hidden = false; }
    [postal, number, extra].forEach(function (f) { f.input.addEventListener("input", reset); });
    go.addEventListener("click", function () {
      go.disabled = true; say(msg, T.saving);
      call(endpoint, Object.assign(fields(), { preview: true })).then(function (r) {
        go.disabled = false; go.hidden = true; msg.textContent = "";
        found.replaceChildren(h("small", { text: T.lookResult }), h("b", { text: (r.address || "").replace(/, (\d{4}) ?([A-Z]{2})/, ", $1 $2") }));
        found.hidden = false; keep.hidden = false;
      }).catch(function (e) { go.disabled = false; say(msg, errText(e), true); });
    });
    keep.addEventListener("click", function () {
      keep.disabled = true;
      call(endpoint, fields()).then(function (r) { keep.disabled = false; return load().then(function () { onSaved(r); }); })
        .catch(function (e) { keep.disabled = false; say(msg, errText(e), true); });
    });
    return [list(postal.row, number.row, extra.row), msg, found, go, keep];
  }

  function homePage() {
    var nodes = nav(T.homeAddress);
    nodes.push(note(T.homeLead));
    addressBlock("/api/home", model.c.home, model.c.home && model.c.home.label, function () { location.hash = "#/"; }).forEach(function (n) { nodes.push(n); });
    render(nodes);
  }

  function workPage() {
    var c = model.c, r = c.routines, nodes = nav(T.workRoutines);
    // Work address
    nodes.push(heading(T.work));
    addressBlock("/api/work", c.work, c.work && c.work.label, function () { location.hash = "#/"; }).forEach(function (n) { nodes.push(n); });
    // Days
    var state = { days: r.workdays.slice(), from: r.commuteFrom, until: r.commuteUntil, off: r.daysOff.slice() };
    var status = message();
    var timer = null;
    function persist() {
      clearTimeout(timer);
      timer = setTimeout(function () {
        call("/api/routines", { workdays: state.days, commute_from: state.from, commute_until: state.until, days_off: state.off })
          .then(function () { say(status, T.saved + "."); return load(); })
          .catch(function (e) { say(status, errText(e), true); });
      }, 500);
    }
    nodes.push(heading(T.workDays));
    var chips = h("div", { class: "days", role: "group", "aria-label": T.workDays });
    T.dayKeys.forEach(function (key, i) {
      var chip = h("button", { class: "day", type: "button", "aria-pressed": String(state.days.indexOf(key) >= 0), text: T.days[i] });
      chip.addEventListener("click", function () {
        var on = chip.getAttribute("aria-pressed") !== "true";
        state.days = on ? state.days.concat([key]) : state.days.filter(function (d) { return d !== key; });
        if (!state.days.length) { state.days = [key]; on = true; }  // at least one work day
        chip.setAttribute("aria-pressed", String(state.days.indexOf(key) >= 0));
        persist();
      });
      chips.append(chip);
    });
    nodes.push(h("div", { class: "list pad" }, chips));
    nodes.push(heading(T.commuteWindow));
    var a = C.timeRow({ label: T.from, value: state.from, step: 900, onChange: function (v) { state.from = v; persist(); } });
    var b = C.timeRow({ label: T.until, value: state.until, step: 900, onChange: function (v) { state.until = v; persist(); } });
    nodes.push(h("div", { class: "list" }, a[0], a[1], b[0], b[1]));
    nodes.push(note(T.windowNote));
    // Days off
    nodes.push(heading(T.daysOffTitle));
    var offList = h("div", { class: "list" });
    var date = h("input", { type: "date", class: "picker", tabindex: "-1", "aria-hidden": "true" });
    var add = h("button", { class: "row link-row", type: "button" }, h("span", { class: "grow", text: T.addDayOff }));
    add.append(date);
    function drawOff() {
      var rows = state.off.slice().sort().map(function (d) {
        var shown = new Date(d + "T12:00:00").toLocaleDateString(NL ? "nl-NL" : "en-GB", { weekday: "short", day: "numeric", month: "long", year: "numeric" });
        var del = h("button", { class: "remove", type: "button", text: T.remove });
        del.addEventListener("click", function () { state.off = state.off.filter(function (x) { return x !== d; }); drawOff(); persist(); });
        return h("div", { class: "row" }, h("span", { class: "grow", text: shown }), del);
      });
      rows.push(add);
      offList.replaceChildren.apply(offList, rows);
    }
    add.addEventListener("click", function () { if (date.showPicker) { try { date.showPicker(); return; } catch (e) { /* fall through */ } } date.focus(); date.click(); });
    date.addEventListener("click", function (e) { e.stopPropagation(); });
    date.addEventListener("change", function () {
      if (!date.value || state.off.indexOf(date.value) >= 0) return;
      state.off.push(date.value); date.value = ""; drawOff(); persist();
    });
    drawOff();
    nodes.push(offList); nodes.push(note(T.daysOffNote)); nodes.push(status);
    render(nodes);
  }

  function newsPage() {
    var nodes = nav(T.news);
    nodes.push(note(T.newsLead));
    var rows = model.c.feeds.map(function (f) {
      var label = h("span", {}, h("span", { class: "title", text: f.name }), f.custom ? h("small", { text: T.custom }) : null);
      return C.switchRow({ label: label, checked: f.enabled, onChange: function (on) {
        call("/api/news", { id: f.id, enabled: on }).then(load).catch(function () { load().then(route); });
      } });
    });
    nodes.push(h("div", { class: "list" }, ...rows));
    render(nodes);
  }

  function devicePage(id) {
    var s = model.s, d = s.devices.filter(function (x) { return x.id === id; })[0];
    if (!d) return location.replace("#/");
    var nodes = nav(d.label || T.device), mine = d.id === s.current;
    nodes.push(list(row(T.pairedOn, new Date(d.pairedAt).toLocaleString(NL ? "nl-NL" : "en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })), mine ? row(T.thisPhone, "") : null));
    var ask = h("button", { class: "danger-row", type: "button", text: T.unpair });
    ask.addEventListener("click", function () {
      var yes = h("button", { class: "sheet-action danger", type: "button", text: T.unpairNow });
      var no = h("button", { class: "sheet-action", type: "button", text: T.cancel });
      var sheet = h("div", { class: "sheet", role: "dialog", "aria-modal": "true", "aria-label": T.sure },
        h("div", { class: "sheet-card" }, h("p", { text: mine ? T.unpairSelf : T.unpairNote }), yes), h("div", { class: "sheet-card" }, no));
      var scrim = h("div", { class: "scrim" }, sheet);
      function close() { scrim.remove(); ask.focus(); }
      no.addEventListener("click", close);
      scrim.addEventListener("click", function (e) { if (e.target === scrim) close(); });
      yes.addEventListener("click", function () {
        call("/api/devices/remove", { id: d.id }).then(function () { if (mine) location.replace("/"); else { scrim.remove(); location.hash = "#/"; } }).catch(function () { scrim.remove(); load().then(route); });
      });
      document.body.append(scrim); no.focus();
    });
    nodes.push(h("div", { class: "list" }, ask));
    render(nodes);
  }

  // ---- routing --------------------------------------------------------------
  function render(nodes) { page.replaceChildren.apply(page, nodes.filter(Boolean)); window.scrollTo(0, 0); }
  function route() {
    if (!model) return;
    var parts = location.hash.replace(/^#\/?/, "").split("/");
    if (parts[0] === "source") sourcePage(parts[1]);
    else if (parts[0] === "home") homePage();
    else if (parts[0] === "work") workPage();
    else if (parts[0] === "news") newsPage();
    else if (parts[0] === "device") devicePage(parts[1]);
    else main();
  }
  window.addEventListener("hashchange", function () { load().then(route).catch(offline); });
  function offline() { if (!page.children.length) page.replaceChildren(note(T.offline)); }
  load().then(route).catch(offline);
  // The overview follows the sources; a form is never redrawn under a person's fingers.
  setInterval(function () {
    var onMain = !location.hash || location.hash === "#/" || location.hash === "#";
    if (document.hidden || !onMain) return;
    load().then(function () { if (!location.hash || location.hash === "#/") route(); }).catch(function () { /* keep what is shown */ });
  }, 30000);
})();
