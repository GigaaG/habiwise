/*
 * Morning Studio presentation: renders a briefing, rotates scenes and drives a
 * Siri Remote-like focus model with the keyboard.
 *
 *   Arrow keys        move focus (never activates anything)
 *   Enter / Space     select the focused item
 *   Escape / Backspace  back (close a sheet, or return focus to the tab bar)
 *   P / Play-Pause    pause or resume automatic scene rotation
 *   S                 open the scenario picker (demo only)
 *   F                 toggle fullscreen
 *
 * This file only reads the briefing; it never contacts a provider.
 */
(function (H) {
  "use strict";

  var nl = H.nl;
  var icon = H.symbols.icon;
  var params = new URLSearchParams(window.location.search);
  var live = window.HABIWISE_LIVE || null;
  var stage = document.getElementById("stage");
  var reducedQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  var SCENE_MS = (Number(params.get("seconds")) || 18) * 1000;
  // Advice cards and the news lead rotate within a scene at this pace.
  var CARD_MS = (Number(params.get("cards")) || 6) * 1000;
  var TZ = "Europe/Amsterdam";

  var state = {
    scenarioId: params.get("scenario") || (live ? "today" : "workday"),
    briefing: null,
    scene: 0,
    paused: params.get("paused") === "1",
    focus: null,
    sheet: null,
    sheetReturn: null,
    rotationStart: Date.now(),
    clockBase: null,
    loadedAt: Date.now(),
    audio: null,
    cards: null,
    lead: null,
  };

  // ---- utilities ------------------------------------------------------------
  function esc(text) {
    return String(text === null || text === undefined ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function reducedMotion() {
    return params.get("motion") === "reduce" || reducedQuery.matches;
  }
  function localToday() {
    return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(new Date());
  }
  function scenario(id) {
    return H.scenarios.filter(function (s) { return s.id === id; })[0];
  }
  // Normal, fresh data carries no status label: provenance and freshness stay
  // in the snapshot. Only stale, unavailable and simulated data are flagged.
  // What the home service says about a source (see serve.py); null when the studio runs alone.
  function svc(b, id) { return (b.service && b.service[id]) || null; }
  function serviceLine(b, id, key, fallback) {
    var t = nl.serviceText[key][svc(b, id)];
    return t || [fallback, ""];
  }
  function emptyState(title, detail) {
    return '<div class="scene-empty">' + icon("info") + "<h3>" + esc(title) + "</h3>" + (detail ? "<p>" + esc(detail) + "</p>" : "") + "</div>";
  }
  // The radar card goes away when it is not set up, and with the whole weather scene when there is no weather.
  function radarOff(b) {
    var r = svc(b, "radar");
    return !b.weather.current || r === "setup" || r === "off";
  }

  function provChip(p) {
    if (!p || p.status === "real") return "";
    return provDetail(p);
  }
  // The "why" sheets name the source in full, without a status dot when fresh.
  function provDetail(p) {
    if (!p) return "";
    var label = p.status === "real" && p.sourceLabel ? p.sourceLabel : nl.provenance[p.status];
    if (p.status === "stale" && p.sourceLabel) label += " · " + (/^[A-Z][a-z]/.test(p.sourceLabel) ? p.sourceLabel.charAt(0).toLowerCase() + p.sourceLabel.slice(1) : p.sourceLabel);
    if (p.status === "stale" && p.forDate) label += " (" + p.forDate.slice(8, 10) + "-" + p.forDate.slice(5, 7) + ")";
    return '<span class="prov prov-' + esc(p.status) + '">' + esc(label) + "</span>";
  }
  function weatherSymbol(condition, hour, solar) {
    var night = solar && solar.sunrise && (hour * 60 < H.briefing.toMin(solar.sunrise) - 30 || hour * 60 > H.briefing.toMin(solar.sunset));
    if (condition === "clear") return night ? "clear-night" : "sun";
    if (condition === "partly-cloudy" && night) return "partly-cloudy-night";
    return condition;
  }

  // ---- scaling -------------------------------------------------------------
  function fit() {
    var scale = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
    stage.style.setProperty("--scale", String(scale));
  }

  function sceneName(id) {
    return nl.sceneName(id, state.briefing.context.dayPart);
  }

  // ---- briefing -------------------------------------------------------------
  function load(id) {
    var isLive = id === "today" && live;
    var base = scenario(isLive ? "workday" : id) || scenario("workday");
    state.scenarioId = isLive ? "today" : base.id;
    state.briefing = isLive
      ? H.briefing.buildLive(base, live, { now: new Date(), today: localToday() })
      : H.briefing.build(base, { today: localToday() });
    state.clockBase = isLive ? null : new Date(state.briefing.context.now).getTime();
    state.loadedAt = Date.now();
    state.audio = JSON.parse(JSON.stringify(state.briefing.audio));
    initRotation();
    window.__briefing = state.briefing; // exposed for inspection and checks
  }

  function now() {
    return state.clockBase === null ? new Date() : new Date(state.clockBase + (Date.now() - state.loadedAt));
  }

  // ---- cards ---------------------------------------------------------------
  // Certainty is not shown as a badge: the copy says "naar verwachting" or
  // "mogelijk" where it matters, and the "Waarom" sheet gives the details.
  // Bin badges: one per distinct kind, each in the colour people know from the bin.
  function binBadges(kinds) {
    var seen = [];
    kinds.forEach(function (k) { if (seen.indexOf(k) < 0) seen.push(k); });
    return '<span class="bin-badges' + (seen.length > 1 ? " multi" : "") + '">' + seen.map(function (k) {
      return '<span class="badge-icon bin-' + esc(k) + '">' + icon("waste-" + k) + "</span>";
    }).join("") + "</span>";
  }

  function adviceCard(a, extraClass, attrs, morning) {
    var copy = morning ? nl.morningAdvice(a) : nl.advice(a);
    return '<button type="button" tabindex="-1" class="card advice tone-' + esc(a.tone) + " " + (extraClass || "") +
      '" data-focus data-focus-id="advice-' + esc(a.id) + '" data-action="why:' + esc(a.id) + '"' + (attrs || "") + ">" +
      (a.kind === "waste-out" && a.params.kinds ? binBadges(a.params.kinds) : '<span class="badge-icon">' + icon(a.symbol) + "</span>") +
      '<span class="copy"><h3>' + esc(copy.title) + "</h3><p>" + esc(copy.detail) + "</p></span></button>";
  }

  function findAdvice(id) {
    var b = state.briefing;
    var all = b.weather.advice.concat(b.household.advice, b.mobility && b.mobility.advice ? [b.mobility.advice] : [], b.morning.advice);
    return all.filter(function (a) { return a.id === id; })[0];
  }

  function adviceProvenance(a) {
    var b = state.briefing;
    var has = function (list) { return list.some(function (x) { return x.id === a.id; }); };
    if (has(b.household.advice)) return b.household.provenance;
    if (a.kind === "waste-out" && b.household.waste) return b.household.waste.provenance;
    if (b.mobility && b.mobility.advice && b.mobility.advice.id === a.id) return b.mobility.provenance;
    return b.weather.provenance;
  }

  // ---- rotation of advice cards and news stories ---------------------------
  // Up to three advice cards. Pinned (urgent) advice stays at the top; the
  // remaining places form a queue like a notification stack: every turn the
  // oldest card leaves at the top, the others move up one place and the next
  // advice enters at the bottom.
  var SLOTS = 3;
  var SHIFT_MS = 700;

  function initRotation() {
    var all = state.briefing.morning.advice;
    var pinned = all.filter(function (a) { return a.pinned; }).slice(0, SLOTS);
    var pool = all.filter(function (a) { return pinned.indexOf(a) < 0; });
    var free = SLOTS - pinned.length;
    state.cards = { pinned: pinned, pool: pool, shown: pool.slice(0, free), next: free, at: Date.now() };
    var stories = [];
    var news = state.briefing.news;
    if (news && news.live) {
      // Real news arrives already selected and balanced by the snapshot builder.
      stories = news.stories.map(function (story) { return { item: story, section: null }; });
    } else {
      var sections = news ? news.sections : [];
      for (var i = 0; i < 3; i++) {
        sections.forEach(function (sec) { if (sec.items[i]) stories.push({ item: sec.items[i], section: sec }); });
      }
    }
    state.lead = { stories: stories, index: 0, at: Date.now() };
  }

  function rotationHeld() {
    return state.paused || state.sheet || inContent();
  }

  function rotateContent() {
    var scene = state.briefing.scenes[state.scene];
    var now = Date.now();
    if (rotationHeld()) { state.cards.at = now; state.lead.at = now; return; }
    var c = state.cards;
    if (scene === "morning" && c.shown.length && c.pool.length > c.shown.length && now - c.at >= CARD_MS) {
      // The shown cards are always consecutive pool entries, so the next one
      // in the pool is never already on screen.
      var candidate = c.pool[c.next % c.pool.length];
      c.next++;
      c.shown.shift();
      c.shown.push(candidate);
      c.at = now;
      advanceQueue(candidate);
      renderPager();
    }
    var l = state.lead;
    if (scene === "news" && l.stories.length > 1 && now - l.at >= CARD_MS + 1000) {
      l.index = (l.index + 1) % l.stories.length;
      l.at = now;
      advanceNews();
    }
  }

  // Runs a shift animation, then settles the final layout without a second
  // transition (cards have a focus transition of their own).
  function settle(el, cls, done) {
    setTimeout(function () {
      el.classList.add("is-settling");
      el.classList.remove(cls);
      done();
      void el.offsetHeight;
      el.classList.remove("is-settling");
    }, SHIFT_MS);
  }

  function advanceQueue(candidate) {
    var q = document.querySelector(".scene-morning .m-queue");
    if (!q) return;
    var html = adviceCard(candidate, "", "", true);
    var first = q.firstElementChild;
    if (reducedMotion() || !first) {
      if (first) first.remove();
      q.insertAdjacentHTML("beforeend", html);
      return;
    }
    q.style.setProperty("--step", first.offsetHeight + parseFloat(getComputedStyle(q).rowGap || "0") + "px");
    q.style.height = q.offsetHeight + "px";
    q.insertAdjacentHTML("beforeend", html);
    void q.offsetHeight;
    q.classList.add("is-shifting");
    settle(q, "is-shifting", function () {
      first.remove();
      q.style.height = "";
      // Focus that arrived during the move must not stay on the card that left.
      if (state.focus === first) setFocus(q.firstElementChild);
    });
  }

  // The story list moves up as the lead story slides out to the left; the
  // top story of the list becomes the new lead.
  function advanceNews() {
    var scene = document.querySelector(".scene-news");
    if (!scene) return;
    var grid = scene.querySelector(".news-grid");
    var first = grid && grid.querySelector(".news-list .story");
    if (reducedMotion() || !first) { scene.innerHTML = renderNews(state.briefing); return; }
    grid.style.setProperty("--step", first.offsetHeight + parseFloat(getComputedStyle(first.parentNode).rowGap || "0") + "px");
    grid.classList.add("is-advancing");
    settle(grid, "is-advancing", function () {
      var focusId = state.focus && scene.contains(state.focus) && state.focus.dataset.focusId;
      scene.innerHTML = renderNews(state.briefing, true);
      if (focusId) setFocus(scene.querySelector('[data-focus-id="' + focusId + '"]') || scene.querySelector('[data-focus-id="news-lead"]'));
    });
  }

  function renderPager() {
    var el = document.getElementById("advice-pager");
    if (!el) return;
    var c = state.cards;
    if (c.pool.length <= c.shown.length) { el.innerHTML = ""; return; }
    el.innerHTML = '<span>Meer adviezen</span><span class="dots">' + c.pool.map(function (a) {
      return "<i" + (c.shown.indexOf(a) >= 0 ? ' class="on"' : "") + "></i>";
    }).join("") + "</span>";
  }

  // ---- scenes --------------------------------------------------------------
  function renderMorning(b) {
    var c = state.cards;
    var cards = c.pinned.map(function (a) { return adviceCard(a, "is-pinned", "", true); }).join("") +
      '<div class="m-queue">' + c.shown.map(function (a) { return adviceCard(a, "", "", true); }).join("") + "</div>";
    // Nothing to do or know: the clock and greeting stand alone, centred, instead of
    // leaving half the screen empty.
    var calm = !c.pinned.length && !c.shown.length;
    return '<div class="m-left' + (calm ? " is-calm" : "") + '">' +
      '<div class="m-date" data-clock="date"></div>' +
      '<div class="m-clock" data-clock="time"></div>' +
      '<h1 class="m-greeting" data-clock="greeting"></h1>' +
      '<p class="m-headline">' + esc(nl.headline(b.morning.headline)) + "</p></div>" +
      (calm ? "" : '<div class="m-right"><div class="m-cards">' + cards + '</div><div id="advice-pager" class="pager"></div></div>');
  }

  // Sun times and expected developments as one chronological line.
  function dayStrip(w, solarHtml, chipHtml) {
    var s = w.solar;
    var rows = w.developments.map(function (d) { return { at: d.at, sym: "clock", text: nl.development(d.kind) }; });
    if (s.provenance.status !== "unavailable") {
      rows.push({ at: s.sunrise, sym: "sunrise", text: "Zon op", sun: true });
      rows.push({ at: s.sunset, sym: "sunset", text: "Zon onder", sun: true });
    }
    rows.sort(function (a, b) { return a.at < b.at ? -1 : a.at > b.at ? 1 : 0; });
    return '<div class="card w-day' + (solarHtml ? " has-solar" : "") + '"><ul class="day-line">' + rows.map(function (r) {
      return '<li class="' + (r.sun ? "sun" : "") + '"><b>' + esc(r.at) + "</b>" + icon(r.sym) + "<span>" + esc(r.text) + "</span></li>";
    }).join("") + (s.provenance.status === "unavailable" ? '<li class="daylight">' + esc(nl.unavailableReason[s.provenance.reason] || "Zonnetijden niet beschikbaar.") + "</li>" : "") + (chipHtml ? '<li class="daylight">' + chipHtml + "</li>" : "") + "</ul>" + (solarHtml || "") + "</div>";
  }


  // ---- solar production (modelled, gross) -----------------------------------
  // Python models the production; these panels only draw what the snapshot holds.
  function solarZone() { return { timeZone: (live && live.timezone) || TZ }; }
  function solarChip(p) {
    return p.status === "stale" ? '<span class="prov prov-stale">' + esc(nl.provenance.stale) + "</span>" : "";
  }
  var SUN = H.solar;

  // Weer: no card of its own (the precipitation card needs the room). Each of the
  // eight hours of the weather strip gets its expected output underneath, and the
  // day strip carries the Dutch statements.
  function solarCells(w) {
    var p = w.production;
    if (!p || p.status === "unavailable") return null;
    var shown = w.hourly.slice(0, 8).map(function (h) {
      var ms = Date.parse(h.validAt);
      return p.hours.filter(function (x) { return x.startMs === ms; })[0] || null;
    });
    // The row only exists when some visible hour has positive expected production.
    var top = Math.max.apply(null, shown.map(function (x) { return x && x.state !== "unknown" ? x.powerW || 0 : 0; }).concat([0]));
    if (top < 0.5) return null;
    return shown.map(function (x) {
      // Unavailable (no forecast) is dashed; a confirmed zero is written as 0 W.
      if (!x || x.state === "unknown") return '<span class="sol is-unknown" title="Geen weersverwachting"><em></em></span>';
      var on = x.powerW >= 0.5;
      return '<span class="sol' + (on ? "" : " is-zero") + (p.status === "stale" ? " is-stale" : "") + '"><b>' + (on ? esc(SUN.power(x.powerW)) : "0 W") + "</b><i style=\"width:" +
        (on ? (x.powerW / top) * 100 : 0) + '%"></i></span>';
    });
  }
  function solarSay(w) {
    var p = w.production;
    if (!p) return "";
    if (p.status === "unavailable") {
      return '<div class="solar-say is-off">' + icon("sun") + "<span><b>Zonneopbrengst</b><span>" + esc(SUN.reasonText(p.reason)) + "</span></span></div>";
    }
    var lines = SUN.summary(p, solarZone());
    return '<div class="solar-say">' + icon("sun") + '<span class="l1"><b>' + esc(lines[0]) + "</b>" + (lines[1] ? "<span>" + esc(lines[1]) + "</span>" : "") + "</span></div>";
  }

  // Thuis: hourly production on exactly the time axis of the price chart.
  function solarChart(p, c) {
    if (!p) return "";
    var zone = c.zone;
    function pos(ms) { return ((ms - c.startMs) / (c.endMs - c.startMs)) * 100; }
    if (p.status === "unavailable") {
      return '<div class="card chart solar-chart is-off"><header><h3>Zonneopbrengst komende 24 uur</h3></header>' +
        '<div class="tariff-status"><span class="estimated">' + icon("info") + esc(SUN.reasonText(p.reason)) + "</span></div></div>";
    }
    var g = SUN.chart(p, c.startMs, c.endMs, zone);
    var bars = g.bars.map(function (x) {
      var left = Math.max(0, pos(x.startMs));
      var right = Math.min(100, pos(x.endMs));
      var height = x.powerW >= 0.5 ? Math.max(2, (x.powerW / g.scaleW) * 100) : 0;
      var cls = "bar" + (x.endMs <= c.nowMs ? " past" : "") + (x.startMs <= c.nowMs && c.nowMs < x.endMs ? " now" : "");
      return '<div class="' + cls + '" style="left:' + left + "%;width:" + (right - left) + '%"><i style="height:' + height + '%"></i></div>';
    }).join("");
    // Unknown hours are left empty and hatched; the first block says why.
    var spans = [];
    g.unknown.forEach(function (x) {
      var last = spans[spans.length - 1];
      if (last && last.endMs === x.startMs) last.endMs = x.endMs; else spans.push({ startMs: x.startMs, endMs: x.endMs });
    });
    var gaps = spans.map(function (x, i) {
      var left = Math.max(0, pos(x.startMs));
      var right = Math.min(100, pos(x.endMs));
      var label = i === 0 && right - left > 14 ? "<em>geen weersverwachting</em>" : "";
      return '<div class="gap" style="left:' + left + "%;width:" + (right - left) + '%">' + label + "</div>";
    }).join("");
    var dividers = "";
    var ticks = "";
    var axis = "";
    for (var t = Math.ceil(c.startMs / 3600000) * 3600000; t < c.endMs; t += 3600000) {
      var parts = H.briefing.zoneParts(t, zone);
      if (parts.m !== 0) continue;
      if (parts.h === 0) dividers += '<span class="midnight" style="left:' + pos(t) + '%"></span>';
      if (parts.h % 3 === 0 && pos(t) > 3) {
        ticks += '<span class="tick" style="left:' + pos(t) + '%"></span>';
        axis += '<span style="left:' + pos(t) + '%">' + String(parts.h).padStart(2, "0") + "</span>";
      }
    }
    var marker = '<span class="now-marker" style="left:' + pos(c.nowMs) + '%"></span>';
    var scale = SUN.power(g.scaleW);
    // The total of exactly this window; with unknown hours only the known part.
    var total = g.partial
      ? (g.windowWh >= 1 ? " · bekende uren ongeveer " + SUN.energy(g.windowWh) : "")
      : " · ongeveer " + SUN.energy(g.windowWh);
    var note = "";
    if (!g.anyPower && !g.unknown.length) note = '<div class="solar-empty">Geen zonneopbrengst verwacht</div>';
    return '<div class="card chart solar-chart' + (p.status === "stale" ? " is-stale" : "") + '"><header><h3>Zonneopbrengst komende 24 uur' + esc(total) + "</h3>" +
      '<div class="chart-legend">' + solarChip(p) + '<span class="scale-note">schaal 0 tot ' + esc(scale) + "</span></div></header>" +
      '<div class="bars solar">' + ticks + dividers + gaps + bars + note + marker + '</div><div class="axis">' + axis + "</div>" + "</div>";
  }

  function renderWeather(b) {
    var w = b.weather;
    var c = w.current;
    var nowHour = H.briefing.toMin(b.context.localTime) / 60;
    var nowMs = now().getTime();
    // Without a radar there is no rain card to fill: it is left out and the rest gets the room.
    var rainCard = radarOff(b) && w.nowcast.provenance.status === "unavailable" ? "" : '<div class="card w-panel rain-card">' + H.rain.chartPanel(w.nowcast, nowMs, provChip(w.nowcast.provenance)) + "</div>";
    var radar = radarOff(b) ? "" : '<div class="w-right">' + H.rain.radarPanel(w, provChip(w.radar.provenance)) + "</div>";
    if (!c) {
      var line = serviceLine(b, "weather", "weather", nl.unavailableReason[w.provenance.reason] || "Er is nu geen weersverwachting.");
      return emptyState(line[0], line[1]);
    }
    var cells = solarCells(w);
    var say = solarSay(w);
    var shownHours = w.hourly.slice(0, 8);
    // The precipitation line only takes room when some hour has something to say.
    var anyPp = shownHours.some(function (h) { return h.precipitationMm > 0 || h.precipitationProbability >= 20; });
    var hours = shownHours.map(function (h, i) {
      var label = h.hour === Math.floor(nowHour) && i === 0 ? "Nu" : String(h.hour).padStart(2, "0") + ":00";
      var pp = h.precipitationMm > 0 ? nl.decimal(Math.round(h.precipitationMm * 10) / 10) + " mm" : h.precipitationProbability >= 20 ? h.precipitationProbability + "%" : "";
      return '<div class="hour' + (i === 0 ? " is-now" : "") + '"><span class="t">' + label + "</span>" +
        icon(weatherSymbol(h.condition, h.hour, w.solar)) + '<span class="temp">' + nl.whole(h.temperatureC) + '</span>' + (anyPp ? '<span class="pp">' + esc(pp) + "</span>" : "") + (cells ? cells[i] || "" : "") + "</div>";
    }).join("");
    var wind = c.windBft === null ? "" : "<span>" + icon("wind") + esc(c.windDirection || "") + " " + c.windBft + " Bft</span>";
    // Without a radar the freed height holds a larger hour strip and, from the same forecast, the hours after it.
    var big = radarOff(b);
    var later = "";
    if (big) {
      var zone = solarZone().timeZone, prevDay = new Date(w.hourly[0].validAt).toLocaleDateString("nl-NL", { weekday: "short", timeZone: zone });
      later = '<div class="card w-hourly is-big is-later">' + w.hourly.slice(8).filter(function (_, i) { return i % 2 === 0; }).slice(0, 8).map(function (h) {
        var day = new Date(h.validAt).toLocaleDateString("nl-NL", { weekday: "short", timeZone: zone });
        var label = (day !== prevDay ? day + " " : "") + String(h.hour).padStart(2, "0") + ":00";
        prevDay = day;
        return '<div class="hour"><span class="t">' + esc(label) + "</span>" + icon(weatherSymbol(h.condition, h.hour, w.solar)) + '<span class="temp">' + nl.whole(h.temperatureC) + "</span></div>";
      }).join("") + "</div>";
    }
    return '<div class="w-left' + (say ? " has-solar" : "") + (cells ? " has-cells" : "") + '"><div class="w-top"><div class="w-now"><span class="w-icon">' + icon(weatherSymbol(c.condition, Math.floor(nowHour), w.solar)) + "</span>" +
      '<div class="w-temp">' + nl.deg(c.temperatureC) + "</div>" +
      '<div class="w-text"><div class="w-cond">' + esc(nl.condition(c.condition)) + "</div>" +
      '<div class="w-meta"><span>Voelt als ' + nl.deg(c.feelsLikeC) + "</span>" + wind +
      "<span>" + nl.deg(c.minC) + " / " + nl.deg(c.maxC) + "</span>" + (b.context.mode === "live" ? provChip(Object.assign({}, w.provenance, { sourceLabel: null })) : "") + "</div></div></div>" +
      '<div class="w-side">' + w.advice.slice(0, 2).map(function (a) { return adviceCard(a); }).join("") + "</div></div>" +
      '<div class="card w-hourly' + (big ? " is-big" : "") + (anyPp ? " has-pp" : "") + (cells ? " has-sol" : "") + '">' + hours + "</div>" + later +
      rainCard + dayStrip(w, say, w.production && w.production.status === "stale" ? solarChip(w.production) : "") + "</div>" + radar;
  }

  // Arrival, not drive length, decides whether an option is better. `sooner` is
  // how many minutes earlier it arrives than leaving now on your route.
  function arrivalNote(sooner) {
    if (sooner >= 5) return { text: "−" + sooner + " min", tone: "good", word: sooner + " min eerder" };
    if (sooner <= -5) return { text: "+" + (-sooner) + " min", tone: "warn", word: (-sooner) + " min later" };
    return { text: "gelijk", tone: "", word: "niet eerder" };
  }

  // Road shields in the Dutch convention: red A roads, yellow N roads.
  function shields(roads) {
    if (!roads || !roads.length) return "";
    return '<span class="shields">' + roads.slice(0, 3).map(function (r) {
      return '<span class="shield shield-' + (r.charAt(0) === "A" ? "a" : r.charAt(0) === "N" ? "n" : "x") + '">' + esc(r) + "</span>";
    }).join("") + "</span>";
  }

  // Compact: your route and up to two alternatives. Later departures live in the
  // advice detail panel.
  function routeLegend(m) {
    var j = m.journey;
    var mine = '<div class="route-row usual"><span class="rname">' + (m.live ? (m.alternatives.some(function (a) { return a.minutes < j.minutes; }) ? (m.yourRoute ? "Jouw route" : "Route") : "Snelste") : "Gebruikelijk") + "</span>" + shields(j.roads) +
      '<span class="rtime"><b>' + j.minutes + " min</b></span></div>";
    var alts = m.alternatives.slice(0, 2).map(function (a) {
      var note = arrivalNote(a.sooner);
      return '<div class="route-row"><span class="rname">Alternatief</span>' + (a.roads ? shields(a.roads) : '<span class="shields"><span class="rtext">' + esc(a.name.replace(/^Via /, "")) + "</span></span>") +
        '<span class="rtime"><b>' + a.minutes + ' min</b> <span class="rnote ' + note.tone + '">' + esc(note.text) + "</span></span></div>";
    }).join("");
    return '<div class="routes">' + mine + alts + "</div>";
  }

  // Detail for the advice sheet: every option by arrival time.
  function comparisonRows(m) {
    var j = m.journey;
    var rows = [["Nu vertrekken", j.minutes + " min", "aankomst " + j.arriveIfLeavingNow, ""]];
    m.alternatives.forEach(function (a) {
      var note = arrivalNote(a.sooner);
      rows.push(["Alternatief " + (a.roads ? a.roads.join(" ") : a.name.replace(/^Via /, "")), a.minutes + " min", "aankomst " + a.arriveAt, note.word]);
    });
    m.later.forEach(function (d) {
      if (!d.available) { rows.push(["Vertrek over " + d.minutesAhead + " min", "niet beschikbaar", "", ""]); return; }
      var note = arrivalNote(d.sooner);
      rows.push(["Vertrek " + d.departAt + (d.sameRoads === false ? " (route kan afwijken)" : ""), d.minutes + " min", "aankomst " + d.arriveAt, note.word]);
    });
    return '<table class="compare">' + rows.slice(0, 6).map(function (r) {
      return "<tr><th>" + esc(r[0]) + "</th><td>" + esc(r[1]) + "</td><td>" + esc(r[2]) + "</td><td>" + esc(r[3]) + "</td></tr>";
    }).join("") + "</table>";
  }

  function eventCard(e, index, staleAt) {
    var copy = nl.eventCopy(e);
    if (staleAt) copy = { title: copy.title, detail: "Gemeld bij de laatste berekening, niet actueel" };
    return '<button type="button" tabindex="-1" class="card event event-' + esc(e.kind) + '" data-focus data-focus-id="event-' + index + '" data-action="event:' + index + '">' +
      '<span class="ei">' + icon(e.kind) + '</span><span class="copy"><h4>' + esc(copy.title) + "</h4><p>" + esc(copy.detail) + "</p></span></button>";
  }

  function mobilityEvents(m) {
    var stale = m.live && m.provenance.status === "stale";
    var cards = m.events.map(function (e, i) { return e.kind === "suspected" && !e.delayMinutes ? "" : eventCard(e, i, stale ? m.journey.departAt : null); }).filter(Boolean);
    if (m.road) {
      var r = m.road;
      cards.unshift('<div class="card event tone-' + (r.slipperyRisk === "high" ? "alert" : "caution") + '"><span class="ei">' + icon("road") + '</span><span class="copy"><h4>Wegdek ' +
        nl.deg(r.surfaceTemperatureC) + ", gladheid " + (r.slipperyRisk === "high" ? "waarschijnlijk" : "mogelijk") + "</h4><p>Gestrooid: " +
        esc(r.gritting.map(function (g) { return g.roads + " " + g.at; }).join(", ")) + ". " + esc(r.ungritted) + " niet.</p></span></div>");
    }
    var info = m.eventsInfo;
    if (info && info.state === "unavailable") {
      cards.push('<div class="card event event-congestion"><span class="ei">' + icon("info") + '</span><span class="copy"><h4>Verkeersmeldingen niet beschikbaar</h4><p>De oorzaak van een vertraging is dan onbekend.</p></span></div>');
    }
    if (info && info.unconfirmed) {
      cards.push('<div class="card event event-congestion"><span class="ei">' + icon("info") + '</span><span class="copy"><h4>' + info.unconfirmed + (info.unconfirmed === 1 ? " melding" : " meldingen") + ' met onbekende richting</h4><p>Ze liggen op je route, maar tellen niet mee als oorzaak.</p></span></div>');
    }
    if (!cards.length) cards.push('<div class="card event no-events"><span class="ei">' + icon("check") + '</span><span class="copy"><h4>Geen meldingen op je route</h4><p>Rustig voor dit tijdstip.</p></span></div>');
    return cards.slice(0, 5).join("");
  }

  function renderMobility(b) {
    var m = b.mobility;
    if (m.unavailable) {
      return '<div class="card mob-empty"><h3>Reistijd niet beschikbaar</h3><p>' + esc(nl.mobilityReason[m.provenance.reason] || "Er is geen actuele reistijd.").replace(/--[a-z-]+/g, '<span class="nowrap">$&</span>') + "</p>" + provChip(m.provenance) + "</div>";
    }
    var j = m.journey;
    var stale = m.live && m.provenance.status === "stale";
    var tone = stale ? "tone-info" : j.delayMinutes === null ? "" : j.delayMinutes >= 20 ? "tone-alert" : j.delayMinutes > 8 ? "tone-caution" : "tone-good";
    var gap = j.delayMinutes === null ? "Geen gebruikelijke reistijd bekend"
      : j.delayMinutes >= 3 ? "+" + j.delayMinutes + " min"
      : j.delayMinutes <= -3 ? "−" + (-j.delayMinutes) + " min" : "Gelijk";
    var versus = j.delayMinutes === null ? "" : "Normaal " + j.normalMinutes + " min";
    var arrival = stale ? "Toen aankomst" : "Aankomst";
    var demoNote = m.live ? "" : '<span class="map-note">' + icon("info") + "Fictieve route</span>";
    return '<div class="card map-card' + (stale ? " is-stale" : "") + '">' + H.map.render(m) +
      '<div class="map-side"><div class="mob-summary"><div class="eyebrow">' + icon("car") + "Naar je werk</div>" +
      '<div class="mob-big"><span class="v">' + j.minutes + '</span><span class="u">min</span></div>' +
      '<div class="mob-arrive">' + arrival + " <b>" + esc(j.arriveIfLeavingNow) + "</b></div>" +
      '<div class="mob-compare"><span class="delta ' + tone + '">' + esc(gap) + "</span><span>" + esc(versus) + "</span></div>" + provChip(m.provenance) + "</div>" +
      routeLegend(m) + "</div>" + demoNote + "</div>" +
      '<div class="mob-side">' + adviceCard(m.advice, "mob-advice") +
      '<div class="mob-events">' + mobilityEvents(m) + "</div></div>";
  }

  var PLAN_NAME = { dishwasher: "Vaatwasser", washer: "Wasmachine", dryer: "Droger", "robot-vacuum": "Robotstofzuiger" };
  function isPlannedRun(a) {
    return !!PLAN_NAME[a.id] && !!a.params.startAt && a.kind !== "washer-postpone";
  }
  // Sort by the real start; the printed time may carry "(morgen)".
  function runStart(a) { return a.chartWindow ? a.chartWindow.startMs : 0; }
  // One card for the day's appliance runs, in the order they start.
  function planCard(list) {
    var rows = list.slice().sort(function (x, y) { return runStart(x) - runStart(y); }).map(function (a) {
      var tail = a.params.solar && a.params.solar.covers ? '<span class="plan-sun">zon</span>' : "";
      return '<li><span class="badge-icon">' + icon(a.symbol) + '</span><span class="plan-time">' + esc(a.params.startAt) + "–" + esc(a.params.finishAt) +
        '</span><span class="plan-name">' + esc(PLAN_NAME[a.id]) + "</span>" + tail + "</li>";
    }).join("");
    return '<div class="card action plan-card tone-good"><h3>Dagplanning</h3><ul>' + rows + "</ul></div>";
  }

  // Household actions share one card: what, by when, and why it matters.
  function actionCard(a) {
    var copy = nl.advice(a);
    var p = a.params;
    var context = {
      "dishwasher-delay": p.beforeDinner === false ? "Vaatwasser · vandaag" : "Vaatwasser · klaar vóór " + p.readyBefore,
      "dishwasher-anytime": p.beforeDinner === false ? "Vaatwasser · vandaag" : "Vaatwasser · klaar vóór " + p.readyBefore,
      "dishwasher-planned": p.startDay === "tomorrow" ? "Vaatwasser · morgen" : "Vaatwasser · vandaag",
      "dishwasher-solar": p.beforeDinner === false ? "Vaatwasser · vandaag" : "Vaatwasser · klaar vóór " + p.readyBefore,
      "dryer-today": "Droger · vandaag",
      "robot-vacuum-today": "Robotstofzuiger",
      "washer-today": "Wasmachine · vandaag",
      "washer-solar": "Wasmachine · vandaag",
      "washer-postpone": "Wasmachine · kan wachten",
      "waste-out": "Afval · vóór " + p.outBy,
    }[a.kind] || "";
    return '<button type="button" tabindex="-1" class="card action tone-' + esc(a.tone) + '" data-focus data-focus-id="advice-' + esc(a.id) + '" data-action="why:' + esc(a.id) + '">' +
      '<span class="action-head"><span class="badge-icon">' + icon(a.symbol) + '</span><span class="eyebrow">' + esc(context) + "</span></span>" +
      "<h3>" + esc(copy.title) + "</h3><p>" + esc(copy.detail) + "</p></button>";
  }

  function hm(ms, zone) {
    var p = H.briefing.zoneParts(ms, zone);
    return String(p.h).padStart(2, "0") + ":" + String(p.m).padStart(2, "0");
  }

  // Why prices stop before the end of the window. Nothing is estimated.
  function gapNote(h, chart) {
    var status = h.tariffs.tomorrow.status;
    var until = hm(chart.knownUntilMs, chart.zone);
    if (h.provenance.status === "stale" || status === "unknown") return "Vanaf " + until + " onbekend: de prijsgegevens zijn verouderd";
    return "Vanaf " + until + " nog niet bekend, verwacht rond " + h.tariffs.tomorrow.publishedAround;
  }

  // The waste card: only on the evening before and on the morning of a collection, and only
  // that collection. On every other day Thuis says nothing about waste.
  function wasteCard(w) {
    var d = w.current;
    var many = d.names.length > 1;
    var one = d.kinds.every(function (k) { return k === d.kinds[0]; });
    // Only streams Habiwise knows are put out at the door; anything else is merely listed.
    var known = !d.kinds.some(function (k) { return k === "other" || k === "textile"; });
    var when = d.out === "tonight" ? "morgen" : "vandaag";
    var stale = w.provenance.status === "stale";
    return '<div class="card waste-card tone-caution' + (stale ? " is-stale" : "") + '">' + binBadges(d.kinds) +
      '<div class="waste-copy"><h3>' + esc(nl.cap(nl.list(d.names))) + "</h3>" +
      "<p>" + (known ? (many ? "Worden " : "Wordt ") + when + " opgehaald." : "Staat " + when + " in de afvalkalender.") + "</p>" +
      (d.out === "tonight" && known ? '<p class="waste-do' + (one ? " bin-" + d.kinds[0] : "") + '">Zet vanavond buiten.</p>' : "") +
      (stale ? '<p class="waste-age">' + icon("clock") + "Schema " + w.ageDays + " dagen oud</p>" : "") + "</div></div>";
  }

  // The same card when the calendar cannot be relied on: no collection days are shown, only what is wrong.
  function wasteUnknownCard(w) {
    return '<div class="card waste-card waste-unknown"><span class="badge-icon">' + icon("alert") + "</span>" +
      '<div class="waste-copy"><h3>Ophaaldagen onbekend</h3><p>' + esc(nl.wasteProblem(w.attention, w.coveredUntil)) + "</p></div></div>";
  }

  // A lasting network problem, or one that was just solved (compact when it shares the slot
  // with a bin card). See the slot rules in renderHousehold.
  function networkCard(n, compact) {
    var t = nl.networkCard(n);
    var tone = n.kind === "solved" ? "tone-good" : n.severity === "critical" ? "tone-alert" : "tone-caution";
    return '<div class="card waste-card net-card ' + tone + (compact ? " is-compact" : "") + '"><span class="badge-icon">' + icon(n.key === "internet-unreachable" && n.kind === "problem" ? "network-off" : "network") + "</span>" +
      '<div class="waste-copy"><h3>' + esc(t.title) + "</h3><p>" + esc(t.detail) + "</p>" +
      (t.since && !compact ? '<p class="waste-age net-since">' + icon("clock") + esc(t.since) + "</p>" : "") +
      (t.more && !compact ? "<p>" + esc(t.more) + "</p>" : "") + "</div></div>";
  }

  // Thuis lays itself out from what exists: advice cards, the price chart and the solar
  // chart are independent, and an unavailable source is one compact line.
  function renderHousehold(b) {
    var h = b.household;
    var prod = h.production || null;
    var solarOn = !!prod && prod.status !== "unavailable";
    var rows = [];
    var html = "";
    function add(row, markup) { rows.push(row); html += markup; }

    if (h.advice.length) {
      // With three or more appliances the cards become one planning card, ordered by time.
      var planned = h.advice.filter(isPlannedRun);
      var plan = planned.length >= 3;
      var cards = (plan ? h.advice.filter(function (a) { return !isPlannedRun(a); }) : h.advice).map(actionCard);
      if (plan) cards.push(planCard(planned));
      var roomy = plan || h.advice.some(function (a) { return a.kind === "washer-postpone"; });
      add(solarOn ? (roomy ? "276px" : "232px") : "280px", '<div class="h-actions" style="--n:' + (cards.length + (plan ? 1 : 0)) + '">' + cards.join("") + "</div>");
    }

    // With a bin card due, price and solar charts share the row with it; otherwise they run full width.
    // One slot beside the charts. No internet outranks everything: other data cannot be right
    // without it. When a bin card is due as well, both show in the slot, the network card compact
    // above it. Otherwise a due bin card goes first (a collection moment is lost if missed), then any
    // network card, then the quiet "pick-up days unknown" flag.
    var net = h.network || null;
    var binNow = h.waste && h.waste.current;
    var down = net && net.kind === "problem" && net.severity === "critical";
    var wasteSide = down && binNow ? '<div class="h-side-stack">' + networkCard(net, true) + wasteCard(h.waste) + "</div>"
      : down ? networkCard(net)
      : binNow ? wasteCard(h.waste)
      : net ? networkCard(net)
      : h.waste && h.waste.attention ? wasteUnknownCard(h.waste) : "";
    var split = !!wasteSide;
    var outer = add;
    if (split) {
      var chartRows = [];
      var chartHtml = "";
      add = function (row, markup) { chartRows.push(row); chartHtml += markup; };
    }
    // One 24-hour window for both charts: the price chart's when it exists.
    var c = h.chart;
    if (!c) {
      var at = now().getTime();
      var from = Math.floor(at / 900000) * 900000;
      c = { startMs: from, endMs: from + 24 * 3600000, nowMs: at, zone: solarZone() };
      var priceLine = serviceLine(b, "zonneplan", "prices", nl.unavailableReason[h.provenance.reason] || "Er zijn geen actuele stroomprijzen.");
      // Alone on the screen, the missing prices are the screen: said once, in the middle.
      if (!prod && !h.advice.length && !wasteSide) return emptyState(priceLine[0], priceLine[1]);
      add("auto", '<div class="card chart is-unavailable"><header><h3>Stroomprijs komende 24 uur</h3></header>' +
        '<div class="tariff-status"><span class="estimated">' + icon("info") + esc(priceLine[0]) + "</span></div></div>");
    } else {
      var lo = c.minPrice;
      var hi = c.maxPrice;
      var pos = function (ms) { return ((ms - c.startMs) / (c.endMs - c.startMs)) * 100; };
      var bars = c.slots.map(function (x) {
        var cls = ["bar"];
        if (x.startMs <= c.nowMs && c.nowMs < x.endMs) cls.push("now");
        var left = Math.max(0, pos(x.startMs));
        var right = Math.min(100, pos(x.endMs));
        var height = 18 + ((x.price - lo) / (hi - lo || 1)) * 82;
        return '<div class="' + cls.join(" ") + '" data-start="' + x.startMs + '" style="left:' + left + "%;width:" + (right - left) + '%"><i style="height:' + height + '%"></i></div>';
      }).join("");
      var marker = '<span class="now-marker" style="left:' + pos(c.nowMs) + '%"><span class="now-label">nu</span></span>';
      // Axis labels at every third local hour; midnight is drawn as a divider.
      var axis = "";
      var ticks = "";
      var dividers = "";
      for (var t = Math.ceil(c.startMs / 3600000) * 3600000; t < c.endMs; t += 3600000) {
        var parts = H.briefing.zoneParts(t, c.zone);
        if (parts.m !== 0) continue;
        if (parts.h === 0) dividers += '<span class="midnight" style="left:' + pos(t) + '%"><em>morgen</em></span>';
        if (parts.h % 3 === 0 && pos(t) > 3) {
          axis += '<span style="left:' + pos(t) + '%">' + String(parts.h).padStart(2, "0") + "</span>";
          ticks += '<span class="tick" style="left:' + pos(t) + '%"></span>';
        }
      }
      var range = lo === null ? "" : " · " + esc(nl.money(lo)) + " tot " + esc(nl.money(hi)) + " per kWh";
      var gap = c.knownUntilMs !== null && c.knownUntilMs < c.endMs;
      // With a solar chart below, its axis serves both charts.
      add(solarOn ? (h.waste ? "minmax(0, 1fr)" : "minmax(0, 1.2fr)") : "minmax(0, 1fr)", '<div class="card chart"><header><h3>Stroomprijs komende 24 uur' + range + "</h3>" +
        '<div class="chart-legend">' + provChip(h.provenance) + "</div></header>" +
        '<div class="bars">' + (solarOn ? ticks : "") + dividers + bars + marker + "</div>" +
        (solarOn ? "" : '<div class="axis">' + axis + "</div>") +
        (gap ? '<div class="tariff-status"><span class="estimated">' + icon("clock") + esc(gapNote(h, c)) + "</span></div>" : "") + "</div>");
    }
    if (prod) add(solarOn ? "minmax(0, 1fr)" : "auto", solarChart(prod, c));
    if (split) {
      add = outer;
      add("minmax(0, 1fr)", '<div class="h-split"><div class="h-charts" style="grid-template-rows:' + chartRows.join(" ") + '">' + chartHtml + "</div>" + wasteSide + "</div>");
    }
    return '<div class="h-layout' + (solarOn ? " has-solar" : "") + '" style="grid-template-rows:' + rows.join(" ") + '">' + html + "</div>";
  }

  var SECTION = { national: "Landelijk", regional: "Regio Schagen", local: "Dichtbij" };
  var FUTURE_SOURCE = { national: "later NOS", regional: "later Noordhollands Dagblad", local: "later lokale bronnen" };

  function storyMeta(s) {
    return esc(SECTION[s.section.id]) + " · " + esc(ago(s.item.minutesAgo));
  }

  var SCOPE = { national: "Landelijk", regional: "Regionaal", local: "Lokaal" };

  function agoText(minutes) {
    if (minutes === null || minutes === undefined) return "";
    if (minutes < 1) return "zojuist";
    if (minutes < 60) return minutes + " min geleden";
    if (minutes < 24 * 60) return Math.floor(minutes / 60) + " uur geleden";
    var days = Math.floor(minutes / 1440);
    return days === 1 ? "gisteren" : days + " dagen geleden";
  }

  function sourceMark(src) {
    // An authorised logo the user supplied locally, else the publisher's name.
    return src.logo
      ? '<img class="source-logo" src="' + esc(src.logo) + '" alt="' + esc(src.name) + '">'
      : '<span class="source-name">' + esc(src.name) + "</span>";
  }

  // When the feeds were last read: the newest retrieval of a usable source, local time.
  function newsUpdated(n) {
    var latest = 0;
    (n.sources || []).forEach(function (src) {
      if (src.provenance !== "unavailable" && src.retrievedAt) latest = Math.max(latest, Date.parse(src.retrievedAt));
    });
    if (!latest) return "";
    var parts = H.briefing.zoneParts(latest, { timeZone: TZ });
    return String(parts.h).padStart(2, "0") + ":" + String(parts.m).padStart(2, "0");
  }

  function newsHead(n) {
    var note = n.missing && n.missing.length ? '<span class="news-note">' + icon("info") + esc(nl.list(n.missing)) + " niet beschikbaar</span>" : "";
    var updated = newsUpdated(n);
    return '<div class="news-head"><div class="eyebrow">' + icon("newspaper") + "Laatste nieuws</div>" +
      '<div class="news-status">' + note + (updated ? '<span class="news-updated">Bijgewerkt ' + esc(updated) + "</span>" : "") + (n.stories.length ? provChip(n.provenance) : "") + "</div></div>";
  }

  function liveStoryMeta(story) {
    // Publication age only; feed freshness is shown once, in the header.
    var time = agoText(story.item.minutesAgo);
    return esc(story.item.source.name) + (time ? " · " + esc(time) : "");
  }

  function renderLiveNews(b, arriving) {
    var n = b.news;
    if (!n.stories.length) {
      var said = svc(b, "news") ? serviceLine(b, "news", "news", "")[0] : nl.newsReason[n.provenance.reason] || nl.newsReason.default;
      return emptyState(said, "");
    }
    var l = state.lead;
    var lead = l.stories[l.index].item;
    var next = [];
    for (var i = 1; i <= Math.min(4, l.stories.length - 1); i++) next.push(l.stories[(l.index + i) % l.stories.length]);
    var dots = l.stories.map(function (_, i) { return "<i" + (i === l.index ? ' class="on"' : "") + "></i>"; }).join("");
    var time = agoText(lead.minutesAgo);
    var long = lead.title.length > 80 ? ' class="is-long"' : "";
    var attribution = '<span class="source">' + sourceMark(lead.source) + (time ? "<span>" + esc(time) + "</span>" : "") + "</span>";
    var dots2 = '<span class="pager lead-dots"><span class="dots">' + dots + "</span></span>";
    var open = '<button type="button" tabindex="-1" class="card lead ' + (lead.photo ? "lead-photo" : "lead-text-only") + (arriving ? " is-arriving" : "") +
      '" data-focus data-focus-id="news-lead" data-action="news:' + esc(lead.id) + '" aria-label="' + esc(lead.source.name + ": " + lead.title) + '">';
    // With a photograph the headline sits in a dark translucent panel over its lower part;
    // without one the typography-led card is an intentional layout of its own.
    var body = lead.photo
      ? '<img class="lead-img" src="' + esc(lead.photo) + '" alt="">' +
        '<span class="lead-panel"><h3' + long + ">" + esc(lead.title) + "</h3>" + attribution + "</span>" +
        (lead.photoCredit ? '<span class="photo-credit">' + esc(lead.photoCredit) + "</span>" : "")
      : '<span class="lead-text"><span class="kicker">' + esc(SCOPE[lead.scope] || lead.scope) + "</span><h3" + long + ">" + esc(lead.title) + "</h3>" +
        (lead.introduction ? "<p>" + esc(lead.introduction) + "</p>" : "") + attribution + "</span>";
    return newsHead(n) + '<div class="news-grid">' + open + body + dots2 + "</button>" +
      '<div class="news-list' + (arriving ? " is-arriving" : "") + '"><h3>Daarna</h3>' + next.map(function (s) {
        return '<button type="button" tabindex="-1" class="card story" data-focus data-focus-id="news-' + esc(s.item.id) + '" data-action="news:' + esc(s.item.id) + '">' +
          '<span class="meta">' + liveStoryMeta(s) + "</span><h4>" + esc(s.item.title) + "</h4></button>";
      }).join("") + "</div></div>";
  }

  function renderNews(b, arriving) {
    if (b.news.live) return renderLiveNews(b, arriving);
    var l = state.lead;
    var lead = l.stories[l.index];
    var next = [];
    for (var i = 1; i <= Math.min(4, l.stories.length - 1); i++) next.push(l.stories[(l.index + i) % l.stories.length]);
    var dots = l.stories.map(function (_, i) { return "<i" + (i === l.index ? ' class="on"' : "") + "></i>"; }).join("");
    return '<div class="news-head"><div class="eyebrow">' + icon("newspaper") + "Laatste nieuws</div>" +
      '<span class="fiction-banner">' + icon("info") + "Fictieve voorbeelden, geen echt nieuws</span></div>" +
      '<div class="news-grid">' +
      '<button type="button" tabindex="-1" class="card lead' + (arriving ? " is-arriving" : "") + '" data-focus data-focus-id="news-lead" data-action="news:' + esc(lead.item.id) + '">' +
      H.artwork.news(lead.item.art) + '<span class="art-label">Illustratie</span>' +
      '<span class="lead-text"><span class="kicker">' + esc(lead.item.category) + "</span><h3>" + esc(lead.item.title) + "</h3>" +
      "<p>" + esc(lead.item.summary) + '</p><span class="source">Fictief · ' + esc(SECTION[lead.section.id]) + ", " + esc(FUTURE_SOURCE[lead.section.id]) +
      " · " + esc(ago(lead.item.minutesAgo)) + '</span></span><span class="pager lead-dots"><span class="dots">' + dots + "</span></span></button>" +
      '<div class="news-list' + (arriving ? " is-arriving" : "") + '"><h3>Daarna</h3>' + next.map(function (s) {
        return '<button type="button" tabindex="-1" class="card story" data-focus data-focus-id="news-' + esc(s.item.id) + '" data-action="news:' + esc(s.item.id) + '">' +
          '<span class="meta">' + storyMeta(s) + "</span><h4>" + esc(s.item.title) + "</h4></button>";
      }).join("") + "</div></div>";
  }

  function ago(minutes) {
    if (minutes < 60) return minutes + " min geleden";
    var h = Math.floor(minutes / 60);
    return h + " uur geleden";
  }

  var RENDER = { morning: renderMorning, weather: renderWeather, mobility: renderMobility, household: renderHousehold, news: renderNews };

  // ---- chrome: tabs, controls, footer ----------------------------------------
  function renderChrome() {
    var b = state.briefing;
    document.getElementById("tabbar").innerHTML = b.scenes.map(function (id, i) {
      return '<button type="button" tabindex="-1" role="tab" class="tab' + (i === state.scene ? " is-current" : "") + '" aria-selected="' + (i === state.scene) +
        '" data-focus data-focus-id="tab-' + id + '" data-action="scene:' + i + '">' + esc(sceneName(id)) + '<span class="progress"><i></i></span></button>';
    }).join("");
    renderControls();
  }

  function renderControls() {
    var a = state.audio;
        document.getElementById("controls").innerHTML =
      '<button type="button" tabindex="-1" class="ctl' + (a.playing ? " is-playing" : "") + '" data-focus data-focus-id="ctl-audio" data-action="sheet:audio" aria-label="Ochtendmuziek: ' + esc(a.playlists.filter(function (p) { return p.id === a.selected; })[0].title) + '">' +
      icon("music") + '<span class="eq"><i></i><i></i><i></i></span></button>' +
      '<button type="button" tabindex="-1" class="ctl" data-focus data-focus-id="ctl-pause" data-action="pause" aria-label="' + (state.paused ? "Rotatie hervatten" : "Rotatie pauzeren") + '">' +
      icon(state.paused ? "play" : "pause") + "</button>" +
      '<button type="button" tabindex="-1" class="ctl" data-focus data-focus-id="ctl-scenario" data-action="sheet:scenario" aria-label="Scenario kiezen">' + icon("sliders") + "</button>";
    restoreFocusClass();
  }

  function renderFooter() {
    var b = state.briefing;
    var simulated = [];
    if (!(b.mobility && (b.mobility.live || b.mobility.unavailable))) simulated.push("verkeer");
    if (!(b.news && b.news.live)) simulated.push("nieuws");
    var travel = b.mobility && b.mobility.unavailable ? "reistijd niet beschikbaar" : "";
    var parts = [travel, simulated.length ? nl.list(simulated) + " gesimuleerd" : ""].filter(Boolean);
    var label = state.scenarioId === "today" ? "Vandaag" + (parts.length ? " · " + parts.join(", ") : "") : "Demo: " + scenario(state.scenarioId).label + " · gesimuleerde gegevens";
    // The actual-data view needs no instructions or status bar; the demonstrations keep it
    // because it says their data is simulated.
    stage.classList.toggle("no-footer", state.scenarioId === "today");
    var status = state.paused ? "Rotatie gepauzeerd" : inContent() ? "Rotatie wacht terwijl je rondkijkt" : "";
    document.getElementById("footer").innerHTML =
      '<span class="scenario">' + icon("sliders") + esc(label) + "</span>" +
      (status ? '<span class="hold">' + esc(status) + "</span>" : "") +
      '<span class="keys"><span><kbd>← →</kbd> focus</span><span><kbd>Enter</kbd> kiezen</span><span><kbd>Esc</kbd> terug</span><span><kbd>P</kbd> pauze</span><span><kbd>S</kbd> scenario</span></span>';
    void b;
  }

  // ---- atmosphere ----------------------------------------------------------
  var particles = { kind: null, drops: [], raf: 0 };

  function applyAtmosphere() {
    var a = state.briefing.morning.atmosphere;
    var el = document.getElementById("atmosphere");
    el.dataset.atmosphere = a.key;
    el.dataset.sky = a.sky;
    el.dataset.phase = a.phase;
    var kind = a.sky === "rain" ? "rain" : a.phase !== "day" && (a.sky === "clear" || a.sky === "frost") ? "stars" : a.sky === "frost" ? "sparkle" : null;
    var current = state.briefing.weather.current;
    startParticles(kind, current ? current.windBft : 0);
  }

  function startParticles(kind, wind) {
    var canvas = document.getElementById("particles");
    var ctx = canvas.getContext("2d");
    cancelAnimationFrame(particles.raf);
    particles.kind = kind;
    var count = kind === "rain" ? 260 : kind === "stars" ? 160 : kind === "sparkle" ? 70 : 0;
    particles.drops = Array.from({ length: count }, function () {
      return { x: Math.random() * 1920, y: Math.random() * (kind === "rain" ? 1080 : 620), v: 0.6 + Math.random() * 0.8, p: Math.random() * Math.PI * 2 };
    });
    var slant = Math.min(6, wind || 0) * 1.2;
    function frame(t) {
      ctx.clearRect(0, 0, 1920, 1080);
      particles.drops.forEach(function (d) {
        if (kind === "rain") {
          if (!reducedMotion()) {
            d.y += 26 * d.v; d.x += slant;
            if (d.y > 1090) { d.y = -30; d.x = Math.random() * 1920; }
          }
          ctx.strokeStyle = "rgba(190, 215, 240," + (0.18 + d.v * 0.12) + ")";
          ctx.lineWidth = 1.5;
          ctx.beginPath(); ctx.moveTo(d.x, d.y); ctx.lineTo(d.x - slant * 3, d.y - 28 * d.v); ctx.stroke();
        } else {
          var tw = reducedMotion() ? 0.7 : 0.5 + 0.5 * Math.sin(t / 900 * d.v + d.p);
          ctx.fillStyle = kind === "sparkle" ? "rgba(220, 245, 255," + tw * 0.6 + ")" : "rgba(255, 255, 255," + tw * 0.7 * (1 - d.y / 700) + ")";
          ctx.beginPath(); ctx.arc(d.x, d.y, d.v * 1.6, 0, Math.PI * 2); ctx.fill();
        }
      });
      if (!reducedMotion() && count) particles.raf = requestAnimationFrame(frame);
    }
    frame(0);
  }

  // ---- full render ---------------------------------------------------------
  function render() {
    var b = state.briefing;
    stage.classList.toggle("reduced-motion", reducedMotion());
    document.getElementById("scenes").innerHTML = b.scenes.map(function (id, i) {
      return '<section class="scene scene-' + id + (id === "weather" && radarOff(b) ? " no-radar" : "") + (i === state.scene ? " is-active" : "") + '" data-scene="' + id + '" aria-label="' + esc(sceneName(id)) + '">' + RENDER[id](b) + "</section>";
    }).join("");
    renderChrome();
    renderFooter();
    applyAtmosphere();
    tickClock();
    renderPager();
    drift();
    mountRain();
  }

  function mountRain() {
    H.rain.mount(document.querySelector(".scene-weather"), {
      radar: state.briefing.weather.radar,
      nowcast: function () { return state.briefing.weather.nowcast; },
      now: function () { return now().getTime(); },
      reduced: reducedMotion(),
    });
  }

  function drift() {
    var offset = reducedMotion() ? 0 : -state.scene * 36;
    document.querySelectorAll(".drift").forEach(function (el, i) {
      el.style.transform = "translateX(" + offset * (i + 1) + "px)";
    });
  }

  function tickClock() {
    var d = now();
    var time = new Intl.DateTimeFormat("nl-NL", { hour: "2-digit", minute: "2-digit", timeZone: TZ }).format(d);
    var date = new Intl.DateTimeFormat("nl-NL", { weekday: "long", day: "numeric", month: "long", timeZone: TZ }).format(d);
    var hour = Number(time.slice(0, 2));
    document.querySelectorAll('[data-clock="time"]').forEach(function (el) { el.textContent = time; });
    document.querySelectorAll('[data-clock="date"]').forEach(function (el) { el.textContent = nl.cap(date); });
    var greeting = nl.greeting(hour, state.briefing && state.briefing.context ? state.briefing.context.dayPart : null);
    document.querySelectorAll('[data-clock="greeting"]').forEach(function (el) { el.textContent = greeting; });
  }

  // ---- scene rotation ------------------------------------------------------
  function setScene(index) {
    var n = state.briefing.scenes.length;
    state.scene = (index + n) % n;
    document.querySelectorAll(".scene").forEach(function (el, i) { el.classList.toggle("is-active", i === state.scene); });
    document.querySelectorAll(".tab").forEach(function (el, i) {
      el.classList.toggle("is-current", i === state.scene);
      el.setAttribute("aria-selected", String(i === state.scene));
    });
    state.rotationStart = Date.now();
    drift();
    renderFooter();
  }

  function inContent() {
    return !!(state.focus && state.focus.closest(".scene"));
  }

  function tick() {
    tickClock();
    rotateContent();
    var bar = document.querySelector(".tab.is-current .progress i");
    var holding = state.paused || state.sheet || inContent();
    if (holding) {
      state.rotationStart = Date.now() - (bar ? parseFloat(bar.dataset.elapsed || "0") : 0);
      return;
    }
    var elapsed = Date.now() - state.rotationStart;
    if (bar) {
      bar.dataset.elapsed = String(elapsed);
      bar.style.width = Math.min(100, (elapsed / SCENE_MS) * 100) + "%";
    }
    if (elapsed >= SCENE_MS) setScene(state.scene + 1);
  }

  // ---- focus engine --------------------------------------------------------
  function focusables() {
    var root = state.sheet ? document.getElementById("sheet-layer") : stage;
    return Array.prototype.filter.call(root.querySelectorAll("[data-focus]"), function (el) {
      var scene = el.closest(".scene");
      return !scene || scene.classList.contains("is-active");
    });
  }

  function setFocus(el) {
    if (state.focus) state.focus.classList.remove("is-focused");
    state.focus = el || null;
    if (el) {
      el.classList.add("is-focused");
      el.focus({ preventScroll: true });
    }
    renderFooter();
  }

  function restoreFocusClass() {
    if (!state.focus) return;
    var id = state.focus.dataset.focusId;
    var match = id && document.querySelector('[data-focus-id="' + id + '"]');
    if (match && match !== state.focus) setFocus(match);
    else if (match) match.classList.add("is-focused");
  }

  function rect(el) { return el.getBoundingClientRect(); }

  function nearest(from, dir, candidates) {
    var a = rect(from);
    var ax = a.left + a.width / 2;
    var ay = a.top + a.height / 2;
    var best = null;
    candidates.forEach(function (el) {
      if (el === from) return;
      var b = rect(el);
      var bx = b.left + b.width / 2;
      var by = b.top + b.height / 2;
      var primary;
      var ortho;
      if (dir === "right") { if (b.left < a.right - 2) return; primary = b.left - a.right; ortho = Math.abs(by - ay); }
      if (dir === "left") { if (b.right > a.left + 2) return; primary = a.left - b.right; ortho = Math.abs(by - ay); }
      if (dir === "down") { if (b.top < a.bottom - 2) return; primary = b.top - a.bottom; ortho = Math.abs(bx - ax); }
      if (dir === "up") { if (b.bottom > a.top + 2) return; primary = a.top - b.bottom; ortho = Math.abs(bx - ax); }
      var score = primary + ortho * 1.6;
      if (!best || score < best.score) best = { el: el, score: score };
    });
    return best ? best.el : null;
  }

  function currentTab() {
    return document.querySelectorAll(".tab")[state.scene];
  }

  function move(dir) {
    var list = focusables();
    if (!state.focus || list.indexOf(state.focus) < 0) {
      setFocus(state.sheet ? list[0] : currentTab());
      return;
    }
    var fromContent = inContent();
    var target;
    if (!fromContent && !state.sheet && dir === "down") {
      // Entering a scene from the tab bar lands on its top row, like tvOS.
      var content = list.filter(function (el) { return el.closest(".scene"); });
      var top = Math.min.apply(null, content.map(function (el) { return rect(el).top; }));
      var row = content.filter(function (el) { return rect(el).top - top < 60; });
      target = row.length ? nearest(state.focus, "down", row) || row[0] : null;
    } else {
      // Sideways moves inside a scene stay in the scene: the tab bar is reached with up.
      var pool = fromContent && (dir === "left" || dir === "right")
        ? list.filter(function (el) { return !el.closest(".topbar"); }) : list;
      target = nearest(state.focus, dir, pool);
    }
    if (target && fromContent && target.closest(".topbar")) target = currentTab();
    if (!target && fromContent && (dir === "left" || dir === "right")) {
      // Swiping past the edge of a scene moves to the neighbouring scene.
      setScene(state.scene + (dir === "right" ? 1 : -1));
      var items = focusables().filter(function (el) { return el.closest(".scene"); });
      if (!items.length) { setFocus(currentTab()); return; }
      items.sort(function (p, q) { return dir === "right" ? rect(p).left - rect(q).left || rect(p).top - rect(q).top : rect(q).right - rect(p).right || rect(p).top - rect(q).top; });
      setFocus(items[0]);
      return;
    }
    if (target) setFocus(target);
    state.rotationStart = Date.now();
  }

  function press(el) {
    el.classList.add("is-pressed");
    setTimeout(function () { el.classList.remove("is-pressed"); }, 120);
  }

  // ---- actions -------------------------------------------------------------
  function activate(el) {
    if (!el) return;
    press(el);
    var action = el.dataset.action || "";
    var parts = action.split(":");
    var verb = parts[0];
    var arg = parts.slice(1).join(":");
    switch (verb) {
      case "scene": setScene(Number(arg)); break;
      case "pause": state.paused = !state.paused; state.rotationStart = Date.now(); renderControls(); renderFooter(); break;
      case "sheet": openSheet(arg); break;
      case "why": openSheet("why:" + arg); break;
      case "news": openSheet("news:" + arg); break;
      case "event": openSheet("event:" + arg); break;
      case "radar": H.rain.activate(); break;
      case "link": el.click(); break;
      case "close": closeSheet(); break;
      case "pair": window.location.href = "/pair"; break;
      case "scenario": closeSheet(); switchScenario(arg); break;
      case "audio-play": state.audio.playing = !state.audio.playing; refreshAudio(); break;
      case "audio-vol": state.audio.volume = Math.max(0, Math.min(100, state.audio.volume + Number(arg))); refreshAudio(); break;
      case "audio-ramp": state.audio.ramp.enabled = !state.audio.ramp.enabled; refreshAudio(); break;
      case "audio-playlist": state.audio.selected = arg; refreshAudio(); break;
      default: break;
    }
  }

  function switchScenario(id) {
    load(id);
    state.scene = 0;
    state.focus = null;
    render();
    setFocus(currentTab());
  }

  function back() {
    if (state.sheet) { closeSheet(); return; }
    if (inContent()) setFocus(currentTab());
  }

  // ---- sheets --------------------------------------------------------------
  function openSheet(kind) {
    state.sheetReturn = state.focus;
    state.sheet = kind;
    var layer = document.getElementById("sheet-layer");
    layer.innerHTML = sheetHtml(kind);
    layer.hidden = false;
    var first = layer.querySelector("[data-autofocus]") || layer.querySelector("[data-focus]");
    setFocus(first);
  }

  function closeSheet() {
    var layer = document.getElementById("sheet-layer");
    layer.hidden = true;
    layer.innerHTML = "";
    state.sheet = null;
    var back = state.sheetReturn;
    state.sheetReturn = null;
    setFocus(back && document.body.contains(back) ? back : currentTab());
  }

  function refreshAudio() {
    var id = state.focus && state.focus.dataset.focusId;
    document.getElementById("sheet-layer").innerHTML = sheetHtml("audio");
    renderControls();
    var again = id && document.querySelector('#sheet-layer [data-focus-id="' + id + '"]');
    state.focus = null;
    setFocus(again || document.querySelector("#sheet-layer [data-focus]"));
  }

  function closeButton(label) {
    return '<button type="button" tabindex="-1" class="pill" data-focus data-focus-id="sheet-close" data-action="close">' + esc(label || "Sluiten") + "</button>";
  }

  function qrSvg(seed) {
    // Decorative QR-style pattern: a concept, deliberately not an encoded link.
    var n = 25;
    var h = 2166136261;
    for (var i = 0; i < seed.length; i++) { h ^= seed.charCodeAt(i); h = Math.imul(h, 16777619); }
    function rnd() { h ^= h << 13; h ^= h >>> 17; h ^= h << 5; return (h >>> 0) / 4294967296; }
    var cells = "";
    function finder(x, y) {
      cells += '<rect x="' + x + '" y="' + y + '" width="7" height="7"/><rect x="' + (x + 1) + '" y="' + (y + 1) + '" width="5" height="5" fill="#fff"/><rect x="' + (x + 2) + '" y="' + (y + 2) + '" width="3" height="3"/>';
    }
    for (var y = 0; y < n; y++) {
      for (var x = 0; x < n; x++) {
        var inFinder = (x < 8 && y < 8) || (x > n - 9 && y < 8) || (x < 8 && y > n - 9);
        if (!inFinder && rnd() > 0.52) cells += '<rect x="' + x + '" y="' + y + '" width="1" height="1"/>';
      }
    }
    finder(0, 0); finder(n - 7, 0); finder(0, n - 7);
    return '<svg viewBox="-1 -1 ' + (n + 2) + " " + (n + 2) + '" shape-rendering="crispEdges" fill="#0b0d12">' + cells + "</svg>";
  }

  function sheetHtml(kind) {
    var b = state.briefing;
    var parts = kind.split(":");
    if (parts[0] === "why") {
      var a = findAdvice(parts[1]);
      var copy = nl.advice(a);
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("info") + "Waarom dit advies?</div>" +
        "<h2>" + esc(copy.title) + '</h2><p class="lead">' + esc(copy.detail) + "</p>" +
        '<dl class="why-grid"><dt>Uitleg</dt><dd>' + esc(copy.why) + "</dd>" +
        (a.id === "departure" && b.mobility && b.mobility.live ? "" : "<dt>Zekerheid</dt><dd>" + esc(nl.certainty[a.certainty]) + "</dd>") +
        "<dt>Gegevens</dt><dd>" + provDetail(adviceProvenance(a)) + "</dd></dl>" +
        (a.id === "departure" && b.mobility && b.mobility.journey && a.kind !== "commute-stale" ? "<h3 class=\"compare-title\">Vergelijking op aankomsttijd</h3>" + comparisonRows(b.mobility) : "") +
        '<div class="actions">' + closeButton() + "</div></div>";
    }
    if (parts[0] === "event") {
      var e = b.mobility.events[Number(parts[1])];
      var ev = nl.eventCopy(e);
      var meaning = {
        incident: "Gemeld door de wegbeheerder. De vertraging is gemeten.",
        roadworks: "Gepland werk met een bekende planning.",
        congestion: "Dagelijkse drukte op dit tijdstip. Geen bijzondere oorzaak.",
        suspected: "Een mogelijke verklaring, afgeleid uit het patroon. Niet bevestigd.",
        reported: "Gemeld door de wegbeheerder (NDW), op je route en in jouw rijrichting. Of dit de vertraging veroorzaakt, is niet vastgesteld.",
      }[e.kind];
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon(e.kind) + esc(nl.event[e.kind]) + "</div>" +
        "<h2>" + esc(ev.title) + '</h2><p class="lead">' + esc(ev.detail) + "</p>" +
        '<dl class="why-grid"><dt>Situatie</dt><dd>' + esc(e.detail || ev.title) + "</dd><dt>Betekenis</dt><dd>" + esc(meaning) + "</dd>" +
        "<dt>Gegevens</dt><dd>" + provDetail(b.mobility.provenance) + "</dd></dl>" +
        '<div class="actions">' + closeButton() + "</div></div>";
    }
    if (parts[0] === "news" && b.news.live) {
      var story = b.news.stories.filter(function (x) { return x.id === parts[1]; })[0];
      if (!story) return "";
      var when = agoText(story.minutesAgo);
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("newspaper") + esc(SCOPE[story.scope] || story.scope) + "</div>" +
        "<h2>" + esc(story.title) + "</h2>" +
        (story.introduction ? "<p>" + esc(story.introduction) + "</p>" : "") +
        '<dl class="why-grid"><dt>Bron</dt><dd class="source-line">' + sourceMark(story.source) + "</dd>" +
        (when ? "<dt>Gepubliceerd</dt><dd>" + esc(when) + "</dd>" : "") +
        "<dt>Gegevens</dt><dd>" + provDetail({ status: story.provenance, sourceLabel: "Via RSS van " + story.source.name }) + "</dd></dl>" +
        '<div class="actions"><a class="pill" tabindex="-1" data-focus data-focus-id="news-open" data-autofocus data-action="link" href="' + esc(story.url) + '" target="_blank" rel="noopener noreferrer">' +
        icon("newspaper") + "Lees het volledige artikel bij " + esc(story.source.name) + "</a>" + closeButton() + "</div></div>";
    }
    if (parts[0] === "news") {
      var item = null;
      b.news.sections.forEach(function (s) { s.items.forEach(function (i) { if (i.id === parts[1]) item = i; }); });
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="news-sheet"><div>' +
        '<div class="eyebrow">' + icon("newspaper") + esc(item.category) + " · fictief voorbeeld</div>" +
        "<h2>" + esc(item.title) + "</h2><p>" + esc(item.summary) + "</p>" +
        '<p class="concept-note">' + icon("phone") + "Scan de code om verder te lezen op je telefoon. Concept: de code verwijst nog nergens naar.</p>" +
        '<div class="actions">' + closeButton() + '</div></div><div class="qr">' + qrSvg(item.id) + "<small>Lees verder op je telefoon</small></div></div></div>";
    }
    if (parts[0] === "audio") {
      var au = state.audio;
      var lists = au.playlists.map(function (p) {
        return '<button type="button" tabindex="-1" class="playlist' + (p.id === au.selected ? " is-selected" : "") + '" data-focus data-focus-id="pl-' + p.id + '" data-action="audio-playlist:' + p.id + '">' +
          '<div class="art art-' + p.id + '">' + icon("music") + '</div><div class="meta"><b>' + esc(p.title) + "</b><span>" + esc(p.mood) + " · " + p.minutes + " min</span></div></button>";
      }).join("");
      var level = Array.from({ length: 10 }, function (_, i) {
        return '<i class="' + (i < Math.round(au.volume / 10) ? "on" : "") + '" style="height:' + (30 + i * 7) + '%"></i>';
      }).join("");
      var r = au.ramp;
      // The switch sits with the volume controls; only the explanation
      // depends on it.
      var rampNote = r.enabled
        ? '<p class="ramp-note">Van ' + r.fromVolume + "% naar " + r.toVolume + "% in " + r.minutes + " minuten</p>"
        : "";
      return '<div class="sheet audio-sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("music") + "Ochtendmuziek</div>" +
        '<h2>Rustig wakker worden</h2><div class="playlists">' + lists + "</div>" +
        '<div class="transport"><button type="button" tabindex="-1" class="ctl-big" data-focus data-focus-id="au-play" data-action="audio-play" data-autofocus aria-label="' + (au.playing ? "Pauzeer" : "Speel af") + '">' + icon(au.playing ? "pause" : "play") + "</button>" +
        '<div class="volume"><button type="button" tabindex="-1" class="pill" data-focus data-focus-id="au-down" data-action="audio-vol:-10" aria-label="Zachter">' + icon("volume-down") + "</button>" +
        '<span class="level">' + level + '</span><button type="button" tabindex="-1" class="pill" data-focus data-focus-id="au-up" data-action="audio-vol:10" aria-label="Harder">' + icon("volume-up") + "</button>" +
        '<span class="secondary">' + au.volume + "%</span></div>" +
        '<button type="button" tabindex="-1" class="pill ramp-switch" role="switch" aria-checked="' + r.enabled + '" data-focus data-focus-id="au-ramp" data-action="audio-ramp">' +
        '<span class="toggle' + (r.enabled ? " on" : "") + '"></span>Langzaam opbouwen</button></div>' +
        rampNote +
        '<p class="concept-note">' + icon("info") + "Concept: er wordt geen muziek afgespeeld en er wordt geen apparaat bediend.</p>" +
        '<div class="actions">' + closeButton("Klaar") + "</div></div>";
    }
    if (parts[0] === "scenario") {
      var options = H.scenarios.map(function (s) { return { id: s.id, label: s.label, description: s.description }; });
      if (live) options.unshift({ id: "today", label: "Vandaag (lokaal)", description: "Echte klok, zon, weer, stroomprijzen, reistijd en nieuws (als ingesteld)" });
      return '<div class="sheet scenario-sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("sliders") + "Demonstratie</div>" +
        '<h2>Kies een scenario</h2><p class="lead">De demonstratiescenario\'s gebruiken fictieve, gesimuleerde gegevens.</p><div class="options">' +
        options.map(function (o) {
          var selected = o.id === state.scenarioId;
          return '<button type="button" tabindex="-1" class="option' + (selected ? " is-selected" : "") + '" data-focus data-focus-id="sc-' + o.id + '" data-action="scenario:' + o.id + '"' + (selected ? " data-autofocus" : "") + ">" +
            "<span><b>" + esc(o.label) + "</b><span>" + esc(o.description) + "</span></span>" + icon("check") + "</button>";
        }).join("") + '</div><div class="actions">' +
        (/^https?:$/.test(window.location.protocol)
          ? '<button type="button" tabindex="-1" class="pill" data-focus data-focus-id="sc-pair" data-action="pair">' + icon("info") + "Telefoon koppelen</button>" : "") +
        '<button type="button" tabindex="-1" class="pill" data-focus data-focus-id="sc-sources" data-action="sheet:sources">' + icon("info") + "Bronnen &amp; licenties</button>" +
        closeButton() + "</div></div>";
    }
    if (parts[0] === "sources") {
      var rows = SOURCES.map(function (s) {
        return "<dt>" + esc(s.name) + "</dt><dd><b>" + esc(s.what) + "</b> " + esc(s.terms) + (s.changes ? " <span class=\"src-note\">" + esc(s.changes) + "</span>" : "") +
          ' <span class="src-link">' + esc(s.link) + "</span></dd>";
      }).join("");
      return '<div class="sheet sources-sheet" role="dialog" aria-modal="true" aria-labelledby="sources-title"><div class="eyebrow">' + icon("info") + "Bronnen &amp; licenties</div>" +
        '<h2 id="sources-title">Waar de gegevens vandaan komen</h2>' +
        '<p class="lead">Ook bij persoonlijk, niet-commercieel gebruik noemt Habiwise de bronnen en de voorwaarden. Gegevens worden lokaal bewerkt; de bewerkingen staan erbij.</p>' +
        '<dl class="src-grid">' + rows + "</dl>" +
        '<div class="actions">' + closeButton() + "</div></div>";
    }
    return "";
  }

  // Central source register for the "Bronnen & licenties" sheet. Compact
  // attributions stay on the screens that need them (Open-Meteo, KNMI, Kadaster,
  // HERE, news publishers); details live here (docs/morning-studio.md#sources).
  var SOURCES = [
    { name: "Open-Meteo", what: "Weersverwachting.", terms: "Licentie CC BY 4.0.", changes: "Tijden en adviezen zijn lokaal omgerekend.", link: "open-meteo.com" },
    { name: "Zonneopbrengst (berekend)", what: "Verwachte bruto opbrengst van jouw installatie, lokaal berekend uit de straling en temperatuur van Open-Meteo.", terms: "Open-Meteo: licentie CC BY 4.0. Modelschatting, geen meting en niet goedgekeurd door Open-Meteo of KNMI.", changes: "Uren van vandaag die al voorbij zijn zijn ook modelschattingen.", link: "open-meteo.com" },
    { name: "KNMI", what: "Neerslagradar (radar_forecast 2.0, KNMI Data Platform).", terms: "Licentie CC BY 4.0.", changes: "Omgerekend naar mm/u en herschaald rond je woning; niet goedgekeurd door KNMI.", link: "dataplatform.knmi.nl" },
    { name: "Kadaster (BRT)", what: "Kaartgegevens, Achtergrondkaart via PDOK.", terms: "Licentie CC BY 4.0.", changes: "Vereenvoudigd en opnieuw vormgegeven.", link: "pdok.nl" },
    { name: "HERE", what: "Reistijden en routes.", terms: "\u00a9 HERE, gebruikt volgens de HERE Platform Terms.", changes: "Maximaal twee uur lokaal bewaard.", link: "here.com" },
    { name: "NDW", what: "Meldingen op de weg.", terms: "Open data, CC0 1.0.", changes: "Gefilterd op jouw route.", link: "opendata.ndw.nu" },
    { name: "Zonneplan", what: "Dynamische stroomprijzen.", terms: "Voorwaarden van Zonneplan; controle van het gebruik loopt nog.", changes: "", link: "zonneplan.nl" },
    { name: "NOS en NH Nieuws", what: "Koppen via officiële RSS-feeds.", terms: "Ongewijzigd, met naam van de uitgever en link naar het artikel.", changes: "", link: "nos.nl, nhnieuws.nl" },
  ];

  // ---- input ---------------------------------------------------------------
  var KEYS = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };

  document.addEventListener("keydown", function (event) {
    var key = event.key;
    if (KEYS[key]) { event.preventDefault(); move(KEYS[key]); return; }
    if (key === "Enter" || key === " ") { event.preventDefault(); activate(state.focus); return; }
    if (key === "Escape" || key === "Backspace") { event.preventDefault(); back(); return; }
    if (key === "p" || key === "P" || key === "MediaPlayPause") {
      event.preventDefault();
      state.paused = !state.paused; state.rotationStart = Date.now(); renderControls(); renderFooter();
      return;
    }
    if (key === "s" || key === "S") { event.preventDefault(); if (!state.sheet) openSheet("scenario"); return; }
    if (key === "f" || key === "F") {
      event.preventDefault();
      if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(function () {});
    }
  });

  document.addEventListener("click", function (event) {
    var el = event.target.closest("[data-focus]");
    if (!el) return;
    setFocus(el);
    // A link opens the publisher's page itself; activating it too would open it twice.
    if (el.tagName !== "A") activate(el);
  });

  // ---- boot ----------------------------------------------------------------
  window.addEventListener("resize", fit);
  reducedQuery.addEventListener("change", render);
  fit();
  load(state.scenarioId);
  var requested = state.briefing.scenes.indexOf(params.get("scene"));
  state.scene = requested >= 0 ? requested : 0;
  render();
  setFocus(params.get("focus") ? document.querySelector('[data-focus-id="' + params.get("focus") + '"]') : currentTab());
  if (params.get("sheet")) openSheet(params.get("sheet"));
  setInterval(tick, 250);

  // The actual-data view is re-evaluated every minute, so data that expires
  // while the studio stays open becomes stale or unavailable on screen.
  function signature(b) {
    var h = b.household;
    var nc = b.weather.nowcast;
    return JSON.stringify([b.context.dayPart, b.context.freeDay, b.morning.headline.kind, b.weather.provenance.status, h.provenance.status,
      nc.provenance.status, nc.advice ? nc.advice.code + nc.advice.computedAt : null, nc.steps.length && nc.steps[0].validAtMs,
      b.morning.advice.map(function (a) { return a.id + a.kind; }), b.weather.hourly.length && b.weather.hourly[0].hour,
      h.tariffs && h.tariffs.tomorrow.status,
      // Solar: status and a coarse remaining-energy figure, so the panels follow the clock.
      b.weather.production && [b.weather.production.status, b.weather.production.reason || null,
        Math.round((b.weather.production.remainingWh || 0) / 50), b.weather.production.peak && b.weather.production.peak.atMs],
      // The rolling price window and its "nu" marker move every quarter-hour.
      h.chart && [h.chart.startMs, h.chart.slots.length],
      b.mobility && b.mobility.provenance ? b.mobility.provenance.status : null,
      b.news && b.news.live ? [b.news.provenance.status, b.news.stories.map(function (x) { return x.id + x.provenance; })] : null]);
  }
  // When the studio is served by `python -m habiwise.serve`, the snapshot is rewritten
  // every few minutes. Load it again as a script (the page allows no other request) and
  // keep the old data when that fails, so one bad read never empties the screen.
  var served = /^https?:$/.test(window.location.protocol);
  function dataKey(value) {
    return JSON.stringify(value, function (key, item) { return key === "generatedAt" ? undefined : item; });
  }
  var shownKey = dataKey(live);
  function reloadLive(done) {
    if (!served) { done(); return; }
    var previous = window.HABIWISE_LIVE;
    var script = document.createElement("script");
    function finish(ok) {
      if (!ok) window.HABIWISE_LIVE = previous;
      else if (window.HABIWISE_LIVE) live = window.HABIWISE_LIVE;
      script.remove();
      done();
    }
    script.onload = function () { finish(true); };
    script.onerror = function () { finish(false); };
    script.src = "data/live.local.js?t=" + Date.now();
    document.head.appendChild(script);
  }
  setInterval(function () {
    if (state.scenarioId !== "today" || state.sheet) return;
    reloadLive(function () {
      if (state.sheet) return;
      var next = H.briefing.buildLive(scenario("workday"), live, { now: new Date(), today: localToday() });
      var key = dataKey(live);
      if (signature(next) === signature(state.briefing) && key === shownKey) return;
      shownKey = key;
      var sceneId = state.briefing.scenes[state.scene];
      var focusId = state.focus && state.focus.dataset.focusId;
      load("today");
      var index = state.briefing.scenes.indexOf(sceneId);
      state.scene = index >= 0 ? index : 0;
      render();
      setFocus((focusId && document.querySelector('[data-focus-id="' + focusId + '"]')) || currentTab());
    });
  }, 60 * 1000);
})((window.Habiwise = window.Habiwise || {}));
