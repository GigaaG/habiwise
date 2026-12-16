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
  function provChip(p) {
    if (!p) return "";
    var label = nl.provenance[p.status];
    if (p.status === "stale" && p.forDate) label += " (" + p.forDate.slice(8, 10) + "-" + p.forDate.slice(5, 7) + ")";
    return '<span class="prov prov-' + esc(p.status) + '">' + esc(label) + "</span>";
  }
  function weatherSymbol(condition, hour, solar) {
    var night = solar && solar.sunrise && (hour * 60 < H.briefing.toMin(solar.sunrise) - 30 || hour * 60 > H.briefing.toMin(solar.sunset));
    if (condition === "clear") return night ? "clear-night" : "sun";
    return condition;
  }

  // ---- scaling -------------------------------------------------------------
  function fit() {
    var scale = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
    stage.style.setProperty("--scale", String(scale));
  }

  // ---- briefing -------------------------------------------------------------
  function load(id) {
    var isLive = id === "today" && live;
    var base = scenario(isLive ? "workday" : id) || scenario("workday");
    state.scenarioId = isLive ? "today" : base.id;
    state.briefing = H.briefing.build(base, { live: isLive ? live : null, today: localToday() });
    state.clockBase = isLive ? null : new Date(state.briefing.context.now).getTime();
    state.loadedAt = Date.now();
    state.audio = JSON.parse(JSON.stringify(state.briefing.audio));
    window.__briefing = state.briefing; // exposed for inspection and checks
  }

  function now() {
    return state.clockBase === null ? new Date() : new Date(state.clockBase + (Date.now() - state.loadedAt));
  }

  // ---- advice card ---------------------------------------------------------
  function adviceCard(a, extraClass) {
    var copy = nl.advice(a);
    return '<button type="button" tabindex="-1" class="card advice tone-' + esc(a.tone) + " " + (extraClass || "") +
      '" data-focus data-focus-id="advice-' + esc(a.id) + '" data-action="why:' + esc(a.id) + '">' +
      '<span class="badge-icon">' + icon(a.symbol) + "</span>" +
      '<span><span class="head"><h3>' + esc(copy.title) + '</h3><span class="tag">' + esc(nl.certainty[a.certainty] || "") + "</span></span>" +
      "<p>" + esc(copy.detail) + "</p></span></button>";
  }

  function findAdvice(id) {
    var b = state.briefing;
    var all = b.morning.advice.concat(b.weather.advice, b.household.advice, b.mobility ? [b.mobility.advice] : []);
    return all.filter(function (a) { return a.id === id; })[0];
  }

  // ---- scenes --------------------------------------------------------------
  function renderMorning(b) {
    var m = b.morning;
    var s = m.solar;
    var solar;
    if (s.provenance.status === "unavailable") {
      solar = '<div class="unavailable">' + icon("daylight") + esc(nl.unavailableReason[s.provenance.reason] || "Zonnetijden niet beschikbaar.") + " " + provChip(s.provenance) + "</div>";
    } else {
      solar = '<div class="item">' + icon("sunrise") + "<span>" + esc(s.sunrise) + '<br><span class="muted">Zonsopkomst</span></span></div>' +
        '<div class="item">' + icon("sunset") + "<span>" + esc(s.sunset) + '<br><span class="muted">Zonsondergang</span></span></div>' +
        '<div class="item">' + icon("daylight") + "<span>" + esc(nl.duration(s.daylightSeconds)) + '<br><span class="muted">Daglicht, ' + esc(nl.signedMinutes(s.daylightChangeSeconds)) + "</span></span></div>" +
        provChip(s.provenance);
    }
    return '<div class="m-left">' +
      '<div class="m-date" data-clock="date"></div>' +
      '<div class="m-clock" data-clock="time"></div>' +
      '<h1 class="m-greeting" data-clock="greeting"></h1>' +
      '<p class="m-headline">' + esc(nl.headline(m.headline)) + "</p>" +
      '<div class="m-solar">' + solar + "</div></div>" +
      '<div class="m-right">' + m.advice.map(function (a) { return adviceCard(a); }).join("") + "</div>";
  }

  function radarArt() {
    return '<svg class="radar-art" viewBox="0 0 150 150" fill="none" stroke="currentColor" stroke-width="2">' +
      '<circle cx="75" cy="75" r="70" stroke-dasharray="6 8"/><circle cx="75" cy="75" r="46" stroke-dasharray="4 8"/>' +
      '<circle cx="75" cy="75" r="22" stroke-dasharray="3 6"/><path d="M75 75 L128 40" stroke-width="3" stroke-linecap="round"/>' +
      '<circle cx="75" cy="75" r="5" fill="currentColor"/></svg>';
  }

  function renderWeather(b) {
    var w = b.weather;
    var c = w.current;
    var nowHour = H.briefing.toMin(b.context.localTime) / 60;
    var hours = w.hourly.map(function (h, i) {
      var label = i === 0 ? "Nu" : String(h.hour).padStart(2, "0") + ":00";
      var pp = h.precipitationMm > 0 ? nl.decimal(h.precipitationMm) + " mm" : h.precipitationProbability >= 20 ? h.precipitationProbability + "%" : "";
      return '<div class="hour' + (i === 0 ? " is-now" : "") + '"><span class="t">' + label + "</span>" +
        icon(weatherSymbol(h.condition, h.hour, b.morning.solar)) + '<span class="temp">' + nl.deg(h.temperatureC) + '</span><span class="pp">' + esc(pp) + "</span></div>";
    }).join("");
    var nc = w.nowcast;
    var max = 6;
    var bars = nc.intensityMmPerHour.map(function (v) {
      return v > 0 ? '<i style="height:' + Math.max(6, Math.min(100, (v / max) * 100)) + '%"></i>' : '<i class="dry" style="height:4px"></i>';
    }).join("");
    var start = H.briefing.toMin(nc.startsAt);
    var axis = [0, 30, 60, 90, 120].map(function (m) { return "<span>" + (m === 0 ? "Nu" : H.briefing.fromMin(start + m)) + "</span>"; }).join("");
    var dev = w.developments.map(function (d) { return '<span class="chip"><b>' + esc(d.at) + "</b>" + esc(nl.development(d.kind)) + "</span>"; }).join("");
    return '<div class="w-now">' + '<span class="w-icon">' + icon(weatherSymbol(c.condition, Math.floor(nowHour), b.morning.solar)) + "</span>" +
      '<div><div class="w-temp">' + nl.deg(c.temperatureC) + '</div><div class="w-cond">' + esc(nl.condition(c.condition)) + "</div>" +
      '<div class="w-meta"><span>Voelt als ' + nl.deg(c.feelsLikeC) + "</span><span>" + icon("wind") + esc(c.windDirection) + " " + c.windBft + " Bft</span>" +
      "<span>" + nl.deg(c.minC) + " / " + nl.deg(c.maxC) + '</span></div><div class="w-dev">' + dev + "</div></div></div>" +
      '<div class="w-side">' + w.advice.slice(0, 2).map(function (a) { return adviceCard(a); }).join("") + "</div>" +
      '<div class="card w-hourly">' + hours + "</div>" +
      '<div class="card w-panel"><header><h3>Neerslag komende 2 uur</h3>' + provChip(nc.provenance) + "</header>" +
      '<div class="nowcast">' + bars + (nc.anyPrecipitation ? "" : '<div class="dry-note">Droog, de komende twee uur</div>') + "</div>" +
      '<div class="nowcast-axis">' + axis + "</div></div>" +
      '<div class="card w-panel radar">' + radarArt() + "<div><h3>KNMI-neerslagradar</h3><p>Hier komt later de live radar voor jouw omgeving.</p>" +
      provChip(w.radar.provenance) + "</div></div>";
  }

  function routeSvg(m) {
    var width = 1720;
    var total = m.route.reduce(function (a, r) { return a + r.normalMinutes; }, 0);
    var x = 20;
    var color = { free: "#30d158", busy: "#ff9f0a", jam: "#ff453a" };
    var out = "";
    var nodes = [{ x: x, label: m.route[0].from }];
    var positions = {};
    m.route.forEach(function (r) {
      var w = (r.normalMinutes / total) * (width - 40);
      var mid = x + w / 2;
      positions[r.road] = { x: x, w: w };
      out += '<line x1="' + (x + 14) + '" y1="80" x2="' + (x + w - 14) + '" y2="80" stroke="' + color[r.status] + '" stroke-width="14" stroke-linecap="round"/>';
      var shield = r.road.charAt(0) === "A" ? { fill: "#e3262d", text: "#fff" } : { fill: "#ffd200", text: "#111" };
      out += '<rect x="' + (mid - 52) + '" y="12" width="104" height="44" rx="8" fill="' + shield.fill + '"/>' +
        '<text x="' + mid + '" y="45" text-anchor="middle" font-size="29" font-weight="700" fill="' + shield.text + '">' + esc(r.road) + "</text>";
      var delay = r.delayMinutes > 0 ? " (+" + r.delayMinutes + ")" : "";
      out += '<text x="' + mid + '" y="128" text-anchor="middle" font-size="27" font-weight="600" fill="' + (r.delayMinutes >= 10 ? color.jam : r.delayMinutes > 0 ? color.busy : "rgba(235,240,255,.74)") + '">' + r.minutes + " min" + delay + "</text>";
      x += w;
      nodes.push({ x: x, label: r.to });
    });
    nodes.forEach(function (n, i) {
      out += '<circle cx="' + n.x + '" cy="80" r="' + (i === 0 || i === nodes.length - 1 ? 14 : 10) + '" fill="#fff"/>';
      var anchor = i === 0 ? "start" : i === nodes.length - 1 ? "end" : "middle";
      out += '<text x="' + n.x + '" y="160" text-anchor="' + anchor + '" font-size="25" fill="rgba(235,240,255,.52)">' + esc(n.label) + "</text>";
    });
    // Mark confirmed incidents and roadworks on their road segment.
    m.events.filter(function (e) { return e.kind === "incident" || e.kind === "roadworks"; }).forEach(function (e, i) {
      var p = positions[e.road];
      if (!p) return;
      var cx = p.x + p.w * (e.kind === "incident" ? 0.72 : 0.3) + i * 4;
      var fill = e.kind === "incident" ? "#ff453a" : "#ff9f0a";
      out += '<circle cx="' + cx + '" cy="80" r="22" fill="' + fill + '" stroke="#0b0f18" stroke-width="4"/>' +
        '<text x="' + cx + '" y="90" text-anchor="middle" font-size="28" font-weight="800" fill="#fff">!</text>';
    });
    return '<svg viewBox="0 0 ' + width + ' 170" preserveAspectRatio="none">' + out + "</svg>";
  }

  function renderMobility(b) {
    var m = b.mobility;
    var j = m.journey;
    var tone = j.delayMinutes >= 20 ? "tone-alert" : j.delayMinutes > 8 ? "tone-caution" : "tone-good";
    var delayText = j.delayMinutes > 0 ? "+" + j.delayMinutes + " min t.o.v. normaal" : "Normale reistijd";
    var events = m.events.length ? m.events.map(function (e) {
      var label = nl.event[e.kind];
      var delay = e.delayMinutes ? '<span class="delay">+' + e.delayMinutes + " min</span> · " : "";
      var detail = e.road + " · " + e.location;
      return '<button type="button" tabindex="-1" class="card event event-' + esc(e.kind) + '" data-focus data-focus-id="event-' + esc(e.kind + e.road) + '" data-action="event:' + m.events.indexOf(e) + '">' +
        '<span class="ei">' + icon(e.kind) + '</span><span><span class="head"><h4>' + esc(label.label) + '</h4><span class="badge">' + esc(label.badge) + "</span></span>" +
        "<p>" + delay + esc(detail) + "</p></span></button>";
    }).join("") : '<div class="card no-events">' + icon("check") + "Geen meldingen op je route.</div>";
    var alt = m.alternative;
    var altText = alt.deltaMinutes < 0 ? (-alt.deltaMinutes) + " min sneller" : alt.deltaMinutes === 0 ? "Even snel" : alt.deltaMinutes + " min langzamer";
    var right = '<div class="card mini ' + (alt.deltaMinutes < -7 ? "tone-good" : "") + '"><span class="mi">' + icon("alternative") + "</span><span><h4>" + esc(alt.name) + ": " + alt.minutes + " min</h4><p>" + esc(altText) + " dan je gebruikelijke route</p></span></div>";
    if (m.road) {
      var r = m.road;
      events = '<div class="card event event-road tone-' + (r.slipperyRisk === "high" ? "alert" : "caution") + '"><span class="ei">' + icon("road") + '</span><span><span class="head"><h4>Wegdek ' +
        nl.deg(r.surfaceTemperatureC) + '</h4><span class="badge">Gladheid ' + (r.slipperyRisk === "high" ? "waarschijnlijk" : "mogelijk") + "</span></span><p>Gestrooid: " +
        esc(r.gritting.map(function (g) { return g.roads + " " + g.at; }).join(", ")) + ". " + esc(r.ungritted) + " niet.</p></span></div>" + events;
    }
    return '<div class="mob-summary"><div class="eyebrow">' + icon("car") + "Naar je werk · N242, A9, A5</div>" +
      '<div class="mob-big"><span class="v">' + j.minutes + '</span><span class="u">min</span></div>' +
      '<div><span class="delta ' + tone + '">' + esc(delayText) + "</span></div>" +
      '<div class="mob-sub">Aankomst ' + esc(j.arriveIfLeavingNow) + " als je nu vertrekt " + provChip(m.provenance) + "</div></div>" +
      adviceCard(m.advice, "mob-advice") +
      '<div class="route">' + routeSvg(m) + "</div>" +
      '<div class="mob-events">' + events + "</div>" +
      '<div class="mob-right">' + right + "</div>";
  }

  function renderHousehold(b) {
    var h = b.household;
    var prices = h.tariffs.today.hourly;
    var dish = h.advice.filter(function (a) { return a.id === "dishwasher"; })[0];
    var others = h.advice.filter(function (a) { return a.id !== "dishwasher"; });
    var lo = Math.min.apply(null, prices);
    var hi = Math.max.apply(null, prices);
    var win = dish.window;
    var dinner = H.briefing.toMin(dish.params.readyBefore) / 60;
    var bars = prices.map(function (p, i) {
      var cls = ["bar"];
      if (i < h.nowHour) cls.push("past");
      if (i === h.nowHour) cls.push("now");
      if (dish.kind === "dishwasher-delay" && i * 60 + 60 > win.start && i * 60 < win.end) cls.push("window");
      if (i === dinner) cls.push("dinner");
      var height = 18 + ((p - lo) / (hi - lo || 1)) * 82;
      return '<div class="' + cls.join(" ") + '">' + (i === h.nowHour ? '<span class="now-label">nu</span>' : "") +
        (i === dinner ? '<span class="dinner-label">eten</span>' : "") + '<i style="height:' + height + '%"></i></div>';
    }).join("");
    var axis = prices.map(function (_, i) { return "<span>" + (i % 3 === 0 ? String(i).padStart(2, "0") : "") + "</span>"; }).join("");
    var tomorrowPublished = h.tariffs.tomorrow.status === "published";
    return '<div class="h-main">' + adviceCard(dish) +
      '<div class="card chart"><header><h3>Stroomprijs vandaag · ' + esc(nl.money(lo)) + " tot " + esc(nl.money(hi)) + " per kWh</h3>" +
      '<div class="chart-legend"><span class="swatch" style="--sw:var(--color-green)">Advies</span>' + provChip(h.provenance) + "</div></header>" +
      '<div class="bars">' + bars + '</div><div class="axis">' + axis + "</div>" +
      '<div class="tariff-status"><span class="known">' + icon("check") + "Vandaag gepubliceerd</span>" +
      '<span class="estimated">' + icon(tomorrowPublished ? "check" : "clock") +
      (tomorrowPublished ? "Morgen gepubliceerd" : "Morgen nog niet bekend, verwacht rond " + esc(h.tariffs.tomorrow.publishedAround) + ". Adviezen voor morgen zijn verwachtingen.") +
      "</span></div></div></div>" +
      '<div class="h-side">' + others.map(function (a) { return adviceCard(a); }).join("") +
      "</div>";
  }

  function renderNews(b) {
    var n = b.news;
    var titles = { national: "Landelijk", regional: "Regio Schagen", local: "Dichtbij" };
    var subtitles = {
      national: "Later via NOS",
      regional: "Later via Noordhollands Dagblad",
      local: "Lokale ontwikkelingen",
    };
    var cols = n.sections.map(function (section) {
      return '<div class="news-col"><header><h3>' + titles[section.id] + "</h3><p>" + esc(subtitles[section.id]) + "</p></header>" +
        section.items.slice(0, 3).map(function (item) {
          return '<button type="button" tabindex="-1" class="card story" data-focus data-focus-id="news-' + esc(item.id) + '" data-action="news:' + esc(item.id) + '">' +
            '<span class="cat">' + esc(item.category) + "<em>Fictief</em></span><h4>" + esc(item.title) + "</h4>" +
            '<span class="ago">' + esc(ago(item.minutesAgo)) + "</span></button>";
        }).join("") + "</div>";
    }).join("");
    return '<div class="news-head"><div class="eyebrow">' + icon("newspaper") + "Nieuws van vanochtend</div>" +
      '<span class="fiction-banner">' + icon("info") + "Fictieve voorbeelden, geen echt nieuws</span></div>" +
      '<div class="news-cols">' + cols + "</div>";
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
        '" data-focus data-focus-id="tab-' + id + '" data-action="scene:' + i + '">' + esc(nl.scenes[id]) + '<span class="progress"><i></i></span></button>';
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
    var label = state.scenarioId === "today" ? "Vandaag · lokale klok en zonnetijden, overige gegevens gesimuleerd" : "Demo: " + scenario(state.scenarioId).label + " · gesimuleerde gegevens";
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
    startParticles(kind, state.briefing.weather.current.windBft);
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
      return '<section class="scene scene-' + id + (i === state.scene ? " is-active" : "") + '" data-scene="' + id + '" aria-label="' + esc(nl.scenes[id]) + '">' + RENDER[id](b) + "</section>";
    }).join("");
    renderChrome();
    renderFooter();
    applyAtmosphere();
    tickClock();
    drift();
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
    var greeting = nl.greeting(hour);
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
      target = nearest(state.focus, dir, list);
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
      case "close": closeSheet(); break;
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
      var section = b.household.advice.indexOf(a) >= 0 ? b.household : b.mobility && b.mobility.advice === a ? b.mobility : b.weather;
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("info") + "Waarom dit advies?</div>" +
        "<h2>" + esc(copy.title) + '</h2><p class="lead">' + esc(copy.detail) + "</p>" +
        '<dl class="why-grid"><dt>Uitleg</dt><dd>' + esc(copy.why) + "</dd>" +
        "<dt>Zekerheid</dt><dd>" + esc(nl.certainty[a.certainty]) + "</dd>" +
        "<dt>Gegevens</dt><dd>" + provChip(section.provenance) + "</dd></dl>" +
        '<div class="actions">' + closeButton() + "</div></div>";
    }
    if (parts[0] === "event") {
      var e = b.mobility.events[Number(parts[1])];
      var label = nl.event[e.kind];
      var meaning = {
        incident: "Bevestigd door de wegbeheerder. De vertraging is gemeten.",
        roadworks: "Gepland werk met een bekende planning.",
        congestion: "Dagelijkse drukte op dit tijdstip. Geen bijzondere oorzaak.",
        suspected: "Een vermoedelijke oorzaak, afgeleid uit het patroon. Niet bevestigd.",
      }[e.kind];
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon(e.kind) + esc(label.badge) + "</div>" +
        "<h2>" + esc(label.label) + " · " + esc(e.road) + '</h2><p class="lead">' + esc(e.location) + (e.delayMinutes ? " · +" + e.delayMinutes + " min" : "") + "</p>" +
        '<dl class="why-grid"><dt>Situatie</dt><dd>' + esc(e.detail || label.label) + "</dd><dt>Betekenis</dt><dd>" + esc(meaning) + "</dd>" +
        "<dt>Gegevens</dt><dd>" + provChip(b.mobility.provenance) + "</dd></dl>" +
        '<div class="actions">' + closeButton() + "</div></div>";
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
      var ramp = '<svg viewBox="0 0 220 70" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M6 64 H214" stroke-opacity=".25"/>' +
        '<path d="M6 ' + (64 - r.fromVolume * 1.4) + " C 80 " + (64 - r.fromVolume * 1.4) + ", 120 " + (64 - r.toVolume * 1.4) + ", 214 " + (64 - r.toVolume * 1.4) + '" stroke="' + (r.enabled ? "#30d158" : "rgba(255,255,255,.35)") + '"/></svg>';
      return '<div class="sheet audio-sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("music") + "Ochtendmuziek</div>" +
        '<h2>Rustig wakker worden</h2><div class="playlists">' + lists + "</div>" +
        '<div class="transport"><button type="button" tabindex="-1" class="ctl-big" data-focus data-focus-id="au-play" data-action="audio-play" data-autofocus aria-label="' + (au.playing ? "Pauzeer" : "Speel af") + '">' + icon(au.playing ? "pause" : "play") + "</button>" +
        '<div class="volume"><button type="button" tabindex="-1" class="pill" data-focus data-focus-id="au-down" data-action="audio-vol:-10" aria-label="Zachter">' + icon("volume-down") + "</button>" +
        '<span class="level">' + level + '</span><button type="button" tabindex="-1" class="pill" data-focus data-focus-id="au-up" data-action="audio-vol:10" aria-label="Harder">' + icon("volume-up") + "</button>" +
        '<span class="secondary">' + au.volume + "%</span></div></div>" +
        '<div class="ramp"><button type="button" tabindex="-1" class="pill" data-focus data-focus-id="au-ramp" data-action="audio-ramp"><span class="toggle' + (r.enabled ? " on" : "") + '"></span>Volume langzaam opbouwen</button>' +
        ramp + '<span class="secondary">' + r.fromVolume + "% naar " + r.toVolume + "% in " + r.minutes + " min</span></div>" +
        '<p class="concept-note">' + icon("info") + "Concept: er wordt geen muziek afgespeeld en er wordt geen apparaat bediend.</p>" +
        '<div class="actions">' + closeButton("Klaar") + "</div></div>";
    }
    if (parts[0] === "scenario") {
      var options = H.scenarios.map(function (s) { return { id: s.id, label: s.label, description: s.description }; });
      if (live) options.unshift({ id: "today", label: "Vandaag (lokaal)", description: "Echte klok en zonnetijden, verder gesimuleerd" });
      return '<div class="sheet" role="dialog" aria-modal="true"><div class="eyebrow">' + icon("sliders") + "Demonstratie</div>" +
        '<h2>Kies een scenario</h2><p class="lead">Alle scenario\'s gebruiken fictieve, gesimuleerde gegevens.</p><div class="options">' +
        options.map(function (o) {
          var selected = o.id === state.scenarioId;
          return '<button type="button" tabindex="-1" class="option' + (selected ? " is-selected" : "") + '" data-focus data-focus-id="sc-' + o.id + '" data-action="scenario:' + o.id + '"' + (selected ? " data-autofocus" : "") + ">" +
            "<span><b>" + esc(o.label) + "</b><span>" + esc(o.description) + "</span></span>" + icon("check") + "</button>";
        }).join("") + "</div></div>";
    }
    return "";
  }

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
    activate(el);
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
})((window.Habiwise = window.Habiwise || {}));
