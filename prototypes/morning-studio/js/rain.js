/*
 * Precipitation on the Weer scene: the two-hour chart with the practical
 * statement, and the regional radar map.
 *
 * Everything is drawn from the local snapshot. The radar frames are rows of
 * intensity classes (see `levels`), not images: nothing is requested and the
 * page never reads a value from a colour. The base map is the shared composed map
 * (basemap.js) in kilometres around the household, whose position is not in the
 * snapshot. Observation and forecast are labelled apart everywhere.
 */
(function (H) {
  "use strict";

  var nl = H.nl;
  var NS = "http://www.w3.org/2000/svg";
  // Class 0 is dry, 1..9 follow `levels` (mm/h lower limits), "." is no data.
  var COLORS = [null, [100, 210, 255, 0.34], [100, 210, 255, 0.55], [100, 210, 255, 0.8], [10, 132, 255, 0.88],
    [94, 92, 230, 0.92], [191, 90, 242, 0.94], [255, 55, 95, 0.95], [255, 159, 10, 0.96], [255, 232, 120, 0.98]];
  var FRAME_MS = 650;
  var HOLD_MS = 1800;
  var UP = 6; // canvas pixels per radar cell: the cells are smoothed, not shown as blocks
  var timer = 0;
  var refreshTimer = 0;
  var view = null;

  function esc(text) {
    return String(text === null || text === undefined ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  // Command-line flags in a reason must not break across lines.
  function reasonHtml(text) {
    return esc(text).replace(/--[a-z-]+/g, '<span class="flag">$&</span>');
  }
  function css(c) { return "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + c[3] + ")"; }
  function colorFor(mm) {
    if (mm === null || mm < 0.1) return null;
    var levels = [0.1, 0.5, 1, 2.5, 5, 7.5, 10, 20, 50];
    var k = 0;
    levels.forEach(function (l, i) { if (mm >= l) k = i + 1; });
    return COLORS[k];
  }
  var TIME = new Intl.DateTimeFormat("nl-NL", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Amsterdam" });
  function clock(ms) { return TIME.format(new Date(ms)); }
  function mm(x) { return nl.decimal(String(Math.round(x * 10) / 10)); }

  // ---- the chart and the statement ---------------------------------------------
  function statementHtml(nc, nowMs) {
    var st = nc.provenance.status;
    if (st === "unavailable") {
      return '<div class="rain-statement"><div class="rs-title muted">Neerslagverwachting niet beschikbaar</div><div class="rs-detail">' +
        reasonHtml(nl.radarReason[nc.provenance.reason] || nl.unavailableReason[nc.provenance.reason] || "Niet beschikbaar.") + "</div></div>";
    }
    if (st === "simulated") {
      return '<div class="rain-statement"><div class="rs-title muted">Gesimuleerde neerslagverwachting</div><div class="rs-detail">Voorbeeldgegevens uit het gekozen scenario, geen radar.</div></div>';
    }
    if (!nc.advice) {
      return '<div class="rain-statement"><div class="rs-title muted">' + (st === "stale" ? "Radargegevens zijn verouderd" : "Advies verouderd") +
        '</div><div class="rs-detail">Een praktisch advies vraagt verse radargegevens.</div></div>';
    }
    var r = nl.rain(nc.advice, nowMs);
    return '<div class="rain-statement tone-' + esc(r.tone) + '"><div class="rs-title">' + esc(r.title) + '</div><div class="rs-detail">' + esc(r.detail) + "</div></div>";
  }

  function chartSvg(nc, nowMs) {
    var W = 1020, plotW = 900, Hh = 118, top = 8, base = Hh - 8;
    var steps = nc.steps.filter(function (s) { return s.validAtMs > nowMs - 12 * 60000; });
    if (!steps.length) return "";
    var t0 = steps[0].validAtMs - 300000;
    var t1 = steps[steps.length - 1].validAtMs;
    var span = t1 - t0;
    var peak = Math.max.apply(null, steps.map(function (s) { return s.mmPerHour || 0; }).concat([0]));
    var max = peak <= 5 ? 5 : peak <= 10 ? 10 : peak <= 20 ? 20 : 50;
    function x(t) { return ((t - t0) / span) * plotW; }
    function y(v) { return base - (Math.min(v, max) / max) * (base - top); }
    var out = '<line class="axis" x1="0" x2="' + plotW + '" y1="' + base + '" y2="' + base + '"/>';
    [[2.5, "matig"], [7.5, "zwaar"]].forEach(function (g) {
      if (g[0] < max) out += '<line class="grid" x1="0" x2="' + plotW + '" y1="' + y(g[0]).toFixed(1) + '" y2="' + y(g[0]).toFixed(1) + '"/><text class="grid-label" x="' + (plotW + 12) + '" y="' + (y(g[0]) + 6).toFixed(1) + '">' + nl.decimal(String(g[0])) + " " + g[1] + "</text>";
    });
    var bw = (plotW / steps.length) * 0.78;
    steps.forEach(function (s) {
      var cx = x(s.validAtMs - 150000);
      var left = (cx - bw / 2).toFixed(1);
      if (s.mmPerHour === null) {
        out += '<rect class="bar missing" x="' + left + '" y="' + top + '" width="' + bw.toFixed(1) + '" height="' + (base - top) + '" rx="5"/>';
        return;
      }
      var h = s.mmPerHour < 0.1 ? 3 : Math.max(8, base - y(s.mmPerHour));
      var c = colorFor(s.mmPerHour);
      var observed = s.kind === "observed";
      out += '<rect class="bar' + (observed ? " observed" : "") + (c ? "" : " dry") + '" x="' + left + '" y="' + (base - h).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + h.toFixed(1) +
        '" rx="5"' + (c ? ' fill="' + css([c[0], c[1], c[2], 1]) + '"' : "") + "/>";
    });
    // The time axis: every half hour, plus the moment now.
    var ticks = "";
    var first = Math.ceil(t0 / 1800000) * 1800000;
    for (var t = first; t <= t1; t += 1800000) {
      if (Math.abs(x(t) - x(nowMs)) < 52) continue; // the label for now takes its place
      ticks += '<line class="tick" x1="' + x(t).toFixed(1) + '" x2="' + x(t).toFixed(1) + '" y1="' + base + '" y2="' + (base + 7) + '"/><text class="tick-label" x="' + x(t).toFixed(1) + '" y="' + (Hh + 26) + '" text-anchor="middle">' + clock(t) + "</text>";
    }
    var nowX = Math.max(0, Math.min(plotW, x(nowMs)));
    var obs = steps[0].kind === "observed";
    out += '<text class="unit-label" x="' + (plotW + 12) + '" y="' + (top + 6) + '">mm/u</text><line class="now" x1="' + nowX.toFixed(1) + '" x2="' + nowX.toFixed(1) + '" y1="' + top + '" y2="' + (base + 7) + '"/>' +
      '<text class="now-label" x="' + nowX.toFixed(1) + '" y="' + (Hh + 26) + '" text-anchor="' + (nowX < 40 ? "start" : "middle") + '">Nu</text>';
    return '<svg class="rain-chart" viewBox="0 0 ' + W + " " + (Hh + 34) + '" role="img" aria-label="Neerslag per vijf minuten, komende uren">' + out + ticks + "</svg>" +
      '<div class="rain-key">' + (steps.some(function (s) { return s.mmPerHour !== null && s.mmPerHour < 0.1; }) ? '<span><i class="k-dry"></i>Droog (0 mm/u)</span>' : "") + (obs ? '<span><i class="k-obs"></i>Radar: analyse nu</span>' : "") + '<span><i class="k-fc"></i>Verwachting</span>' +
      (steps.some(function (s) { return s.mmPerHour === null; }) ? '<span><i class="k-miss"></i>Gegevens ontbreken</span>' : "") + "</div>";
  }

  function chartPanel(nc, nowMs, extra) {
    var head = '<header><h3>Neerslag komende 2 uur</h3>' + (extra || "") + "</header>";
    return head + '<div class="rain-body">' + statementHtml(nc, nowMs) + '<div class="rain-chart-wrap">' + (nc.steps.length ? chartSvg(nc, nowMs) : "") + "</div></div>";
  }

  // ---- the map ---------------------------------------------------------------
  var MAP_PX = 556; // the square map, in the same pixels as the CSS
  function projector(radar) {
    var r = radar.radiusKm + 0.5;
    var k = MAP_PX / (2 * r);
    return function (x, y) { return [(x + r) * k, (r - y) * k]; };
  }

  function baseSvg(radar) {
    return '<svg class="rm-base" viewBox="0 0 ' + MAP_PX + " " + MAP_PX + '" aria-hidden="true">' +
      H.basemap.layers(radar.map, projector(radar), [0, 0, MAP_PX, MAP_PX]) + "</svg>";
  }

  function km2px(radar) { return (radar.radiusKm >= 30 ? 10 : 5) * MAP_PX / (2 * (radar.radiusKm + 0.5)); }

  function overlaySvg(radar) {
    var r = radar.radiusKm + 0.5;
    var k = MAP_PX / (2 * r);
    var project = projector(radar);
    var home0 = project(0, 0);
    // Keep names off the home marker, the time badge (top left), the north arrow and the scale bar.
    var out = H.basemap.labels(radar.map, project, { bounds: [MAP_PX, MAP_PX], avoid: [
      [home0[0] - 24, home0[1] - 24, home0[0] + 24, home0[1] + 24], [8, 8, 290, 64], [MAP_PX - 60, 8, MAP_PX - 4, 72], [8, MAP_PX - 60, 8 + km2px(radar) + 70, MAP_PX - 4]] });
    var km = radar.radiusKm >= 30 ? 10 : 5;
    var bar = km * k, bx = 18, by = MAP_PX - 18;
    out += '<g class="scale"><polyline points="' + bx + "," + (by - 7) + " " + bx + "," + by + " " + (bx + bar).toFixed(1) + "," + by + " " + (bx + bar).toFixed(1) + "," + (by - 7) +
      '"/><text x="' + (bx + bar / 2).toFixed(1) + '" y="' + (by - 12) + '" text-anchor="middle">' + km + " km</text></g>";
    var home = project(0, 0);
    out += '<g class="home"><circle class="halo" cx="' + home[0].toFixed(1) + '" cy="' + home[1].toFixed(1) + '" r="15"/><circle class="dot" cx="' + home[0].toFixed(1) + '" cy="' + home[1].toFixed(1) + '" r="7"/></g>';
    out += '<g class="north"><path d="M' + (MAP_PX - 26) + ",16 l-7,14 h14z\"/><text x=\"" + (MAP_PX - 26) + '" y="58" text-anchor="middle">N</text></g>';
    return '<svg class="rm-overlay" viewBox="0 0 ' + MAP_PX + " " + MAP_PX + '" aria-hidden="true">' + out + "</svg>";
  }

  function legendHtml() {
    var chips = COLORS.slice(1).map(function (c) { return '<i style="background:' + css([c[0], c[1], c[2], 1]) + '"></i>'; }).join("");
    return '<div class="rm-legend"><div class="chips">' + chips + '</div><div class="labels"><span>0,1</span><span>1</span><span>2,5</span><span>5</span><span>10</span><span>50 mm/u</span></div></div>';
  }

  function radarPanel(w, chip) {
    var radar = w.radar;
    var p = radar.provenance;
    var head = "<header><h3>Regenradar</h3>" + chip + "</header>";
    if (p.status === "unavailable" || !radar.frames) {
      return '<div class="card w-panel radar-card is-empty">' + head + '<div class="rm-empty"><svg viewBox="0 0 150 150" fill="none" stroke="currentColor" stroke-width="3"><circle cx="75" cy="75" r="62" stroke-dasharray="6 9"/><circle cx="75" cy="75" r="38" stroke-dasharray="4 8"/><circle cx="75" cy="75" r="5" fill="currentColor"/></svg><p>' +
        reasonHtml(nl.radarReason[p.reason] || nl.unavailableReason[p.reason] || "Niet beschikbaar.") + "</p></div></div>";
    }
    var dots = radar.frames.map(function (f, i) { return '<i data-frame="' + i + '" class="' + (f.kind === "observed" ? "obs" : "") + '"></i>'; }).join("");
    return '<button type="button" tabindex="-1" class="card w-panel radar-card" data-focus data-focus-id="radar" data-action="radar" aria-label="Regenradar: Enter pauzeert of stapt door de beelden">' +
      head + '<div class="rm" style="--size:' + radar.size + '">' + baseSvg(radar) + '<canvas class="rm-rain" width="' + radar.size * UP + '" height="' + radar.size * UP + '"></canvas>' + overlaySvg(radar) +
      '<div class="rm-badge"><b data-rm="kind"></b><span data-rm="time"></span></div></div>' +
      '<div class="rm-track" aria-hidden="true">' + dots + "</div>" + legendHtml() +
      '<footer class="rm-foot">' + "Bron: KNMI" + (radar.map ? " · " + H.basemap.attribution(radar.map) : " · kaart niet beschikbaar") + "</footer></button>";
  }

  // ---- animation ---------------------------------------------------------------
  var small = null;
  function paint(radar, canvas, index) {
    var n = radar.size;
    if (!small || small.width !== n) { small = document.createElement("canvas"); small.width = n; small.height = n; }
    var sctx = small.getContext("2d");
    var img = sctx.createImageData(n, n);
    var rows = radar.frames[index].rows;
    for (var j = 0; j < n; j++) {
      for (var i = 0; i < n; i++) {
        var ch = rows[j].charAt(i);
        var c = ch === "." || ch === "0" ? null : COLORS[Number(ch)];
        if (!c) continue;
        var o = (j * n + i) * 4;
        img.data[o] = c[0]; img.data[o + 1] = c[1]; img.data[o + 2] = c[2]; img.data[o + 3] = Math.round(c[3] * 255);
      }
    }
    sctx.putImageData(img, 0, 0);
    var ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
  }

  function show(index) {
    var v = view;
    if (!v) return;
    v.index = index;
    var f = v.radar.frames[index];
    paint(v.radar, v.canvas, index);
    var observed = f.kind === "observed";
    var kind = v.root.querySelector('[data-rm="kind"]');
    var time = v.root.querySelector('[data-rm="time"]');
    kind.textContent = observed ? "Radar, analyse" : "Verwachting";
    kind.className = observed ? "is-observed" : "is-forecast";
    var ahead = Math.round((f.validAtMs - v.now()) / 60000);
    time.textContent = clock(f.validAtMs) + (observed || ahead <= 0 ? "" : " · over " + ahead + " min");
    v.root.querySelectorAll(".rm-track i").forEach(function (d, i) {
      d.classList.toggle("is-current", i === index);
      d.classList.toggle("is-past", i < index);
    });
  }

  function nextDelay(index, total) {
    return index === 0 ? HOLD_MS : index === total - 1 ? HOLD_MS : FRAME_MS;
  }

  function loop() {
    var v = view;
    if (!v) return;
    clearTimeout(timer);
    if (v.reduced || v.paused) return;
    timer = setTimeout(function () {
      if (view !== v || v.paused) return;
      // Only draw while the scene is shown; the page keeps no hidden animation busy.
      var scene = v.root.closest(".scene");
      if (!scene || scene.classList.contains("is-active")) show((v.index + 1) % v.radar.frames.length);
      loop();
    }, nextDelay(v.index, v.radar.frames.length));
  }

  /** The frame that covers `now`: the first one that ends after it, else the last. */
  function currentFrame(radar, nowMs) {
    for (var i = 0; i < radar.frames.length; i++) if (radar.frames[i].validAtMs > nowMs) return i;
    return radar.frames.length - 1;
  }

  function mount(scene, options) {
    unmount();
    if (!scene) return;
    var root = scene.querySelector(".radar-card:not(.is-empty)");
    var radar = options.radar;
    if (root && radar && radar.frames) {
      view = { root: root, radar: radar, canvas: root.querySelector("canvas"), index: 0, paused: false, reduced: options.reduced, now: options.now };
      // Reduced motion shows one still frame, the one for now. Otherwise the
      // loop starts at the observation and runs through the forecast.
      show(options.reduced ? currentFrame(radar, options.now()) : 0);
      loop();
    }
    // The statement and the chart follow the clock without a new snapshot.
    var panel = scene.querySelector(".rain-card");
    if (panel) {
      clearInterval(refreshTimer);
      refreshTimer = setInterval(function () { refreshChart(panel, options); }, 30000);
    }
  }

  function refreshChart(panel, options) {
    var nc = options.nowcast();
    if (!nc || !document.body.contains(panel)) return;
    var chip = panel.querySelector("header .prov");
    panel.innerHTML = chartPanel(nc, options.now(), chip ? chip.outerHTML : "");
  }

  function unmount() { clearTimeout(timer); clearInterval(refreshTimer); view = null; }

  /** Enter on the radar card: pause or resume, or step on when motion is reduced. */
  function activate() {
    var v = view;
    if (!v) return;
    if (v.reduced) { show((v.index + 1) % v.radar.frames.length); return; }
    v.paused = !v.paused;
    v.root.classList.toggle("is-paused", v.paused);
    if (!v.paused) loop();
  }

  H.rain = { chartPanel: chartPanel, radarPanel: radarPanel, mount: mount, unmount: unmount, activate: activate };
})((window.Habiwise = window.Habiwise || {}));
