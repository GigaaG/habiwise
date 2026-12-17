/*
 * Simulated route map for the Mobility scene, drawn locally as SVG.
 *
 * The basemap is a hand-drawn, simplified outline of the area between Schagen
 * and Hoofddorp: coastline, lakes, the North Sea Canal and a few place names.
 * It is approximate, made for this prototype and not derived from map tiles or
 * proprietary artwork. Road shields are plain shapes in the Dutch colour
 * convention (red A roads, yellow N roads). Nothing here is a routing result.
 *
 * A native tvOS client would draw the map with MapKit and overlay route
 * geometry from a routing source; route calculation stays separate.
 */
(function (H) {
  "use strict";

  var W = 1060;
  var HEIGHT = 760;
  var NORTH = 52.86;
  var SOUTH = 52.25;
  var CENTER_LON = 4.74;
  var K = HEIGHT / (NORTH - SOUTH);
  var KX = K * Math.cos((((NORTH + SOUTH) / 2) * Math.PI) / 180);

  function x(lon) { return W / 2 + (lon - CENTER_LON) * KX; }
  function y(lat) { return (NORTH - lat) * K; }
  function pt(p) { return x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1); }
  function poly(points) { return points.map(pt).join(" "); }

  // Simplified outlines as [longitude, latitude].
  var COAST = [[4.73, 52.9], [4.695, 52.84], [4.655, 52.77], [4.64, 52.73], [4.625, 52.66], [4.618, 52.62],
    [4.6, 52.555], [4.585, 52.495], [4.555, 52.465], [4.525, 52.375], [4.43, 52.24]];
  var LAKES = [[5.08, 52.9], [5.105, 52.775], [5.22, 52.755], [5.29, 52.7], [5.2, 52.675], [5.07, 52.642],
    [5.08, 52.6], [5.055, 52.52], [5.11, 52.455], [5.03, 52.42], [4.995, 52.385], [5.01, 52.355], [5.07, 52.322],
    [5.13, 52.345], [5.2, 52.4], [5.31, 52.455], [5.43, 52.51], [5.52, 52.57], [5.8, 52.62], [5.8, 52.9]];
  var CANAL = [[4.555, 52.465], [4.62, 52.465], [4.68, 52.455], [4.76, 52.43], [4.83, 52.41], [4.9, 52.386], [5.0, 52.38]];
  var DIKE = [[5.29, 52.7], [5.43, 52.51]];
  var PLACES = [
    { name: "Alkmaar", at: [4.748, 52.632], side: "left" },
    { name: "Hoorn", at: [5.058, 52.645], side: "right" },
    { name: "Purmerend", at: [4.946, 52.505], side: "right" },
    { name: "Amsterdam", at: [4.9, 52.37], side: "right" },
  ];
  var WATER_LABELS = [
    { name: "Noordzee", at: [4.33, 52.275] },
    { name: "Markermeer", at: [5.2, 52.52] },
    { name: "IJsselmeer", at: [5.17, 52.78] },
  ];

  var STATUS = { free: "#30d158", busy: "#ff9f0a", jam: "#ff453a" };
  var ALT_COLOR = "rgba(190, 205, 235, 0.62)";

  function esc(text) {
    return String(text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Point at a fraction of a polyline's length.
  function along(path, fraction) {
    var lengths = [];
    var total = 0;
    for (var i = 1; i < path.length; i++) {
      var d = Math.hypot(x(path[i][0]) - x(path[i - 1][0]), y(path[i][1]) - y(path[i - 1][1]));
      lengths.push(d);
      total += d;
    }
    var target = total * fraction;
    for (var j = 0; j < lengths.length; j++) {
      if (target <= lengths[j] || j === lengths.length - 1) {
        var t = lengths[j] ? Math.min(1, target / lengths[j]) : 0;
        return [x(path[j][0]) + (x(path[j + 1][0]) - x(path[j][0])) * t, y(path[j][1]) + (y(path[j + 1][1]) - y(path[j][1])) * t];
      }
      target -= lengths[j];
    }
    return [x(path[0][0]), y(path[0][1])];
  }

  function shieldWidth(road) { return 20 + road.length * 17; }

  /** Road shield: red with white text for A roads, yellow with black text for N roads. */
  function shield(road, cx, cy) {
    var motorway = road.charAt(0) === "A";
    var w = shieldWidth(road);
    return '<g class="shield"><rect x="' + (cx - w / 2) + '" y="' + (cy - 20) + '" width="' + w + '" height="40" rx="7" fill="' +
      (motorway ? "#d52b1e" : "#f6c800") + '" stroke="' + (motorway ? "#fff" : "#1a1a1a") + '" stroke-width="2.5"/>' +
      '<text x="' + cx + '" y="' + (cy + 9) + '" text-anchor="middle" font-size="25" font-weight="700" fill="' + (motorway ? "#fff" : "#111") + '">' + esc(road) + "</text></g>";
  }

  function pillWidth(text) { return 24 + text.length * 13; }

  function pill(text, cx, cy, tone) {
    var w = pillWidth(text);
    return '<g><rect x="' + (cx - w / 2) + '" y="' + (cy - 19) + '" width="' + w + '" height="38" rx="19" fill="' + (tone || "rgba(16,20,30,.9)") +
      '" stroke="rgba(255,255,255,.22)"/><text x="' + cx + '" y="' + (cy + 8) + '" text-anchor="middle" font-size="23" font-weight="600" fill="#fff">' + esc(text) + "</text></g>";
  }

  function line(points, stroke, width, extra) {
    return '<polyline points="' + poly(points) + '" fill="none" stroke="' + stroke + '" stroke-width="' + width + '" stroke-linecap="round" stroke-linejoin="round"' + (extra || "") + "/>";
  }

  function joined(segments) {
    return segments.reduce(function (all, s) { return all.concat(all.length ? s.path.slice(1) : s.path); }, []);
  }

  function pathLength(path) {
    var total = 0;
    for (var i = 1; i < path.length; i++) total += Math.hypot(x(path[i][0]) - x(path[i - 1][0]), y(path[i][1]) - y(path[i - 1][1]));
    return total;
  }

  // Where a road's shield sits along its segment, chosen to keep labels apart.
  var SHIELD_AT = { N242: 0.5, A9: 0.22, A5: 0.5, N203: 0.45, N245: 0.55, A7: 0.5, A10: 0.3 };

  /**
   * render(mobility) -> SVG markup.
   * Uses mobility.route[].path, mobility.alternatives[].segments[].path and
   * mobility.events (incidents and roadworks get a marker on their segment).
   */
  function render(m) {
    var out = '<rect width="' + W + '" height="' + HEIGHT + '" fill="#1a2230"/>';
    out += '<polygon points="' + pt([3.9, 52.9]) + " " + poly(COAST) + " " + pt([3.9, 52.2]) + '" fill="#0e1828"/>';
    out += '<polygon points="' + poly(LAKES) + '" fill="#0e1828"/>';
    out += line(CANAL, "#0e1828", 7);
    out += line(DIKE, "rgba(255,255,255,.12)", 3);
    WATER_LABELS.forEach(function (w) {
      out += '<text class="water" x="' + x(w.at[0]) + '" y="' + y(w.at[1]) + '" text-anchor="middle">' + esc(w.name) + "</text>";
    });
    PLACES.forEach(function (p) {
      var px = x(p.at[0]);
      var py = y(p.at[1]);
      out += '<circle cx="' + px + '" cy="' + py + '" r="4" fill="rgba(235,240,255,.45)"/>' +
        '<text class="place" x="' + (px + (p.side === "left" ? -12 : 12)) + '" y="' + (py + 8) + '" text-anchor="' + (p.side === "left" ? "end" : "start") + '">' + esc(p.name) + "</text>";
    });

    // Alternatives below the usual route. Shields sit on the road itself and
    // each alternative carries its travel time under its first own shield.
    var labelled = {};
    m.route.forEach(function (r) { labelled[r.road] = true; });
    var labels = "";
    m.alternatives.forEach(function (alt, i) {
      out += line(joined(alt.segments), ALT_COLOR, 7, ' stroke-dasharray="1 13"');
      var first = true;
      alt.segments.forEach(function (s) {
        if (labelled[s.road] || pathLength(s.path) < 80) return;
        labelled[s.road] = true;
        var p = along(s.path, SHIELD_AT[s.road] || 0.5);
        labels += shield(s.road, p[0], p[1]);
        if (first) labels += pill(alt.minutes + " min", p[0], p[1] + 44, i === 0 && alt.deltaMinutes <= -8 ? "rgba(26,96,52,.95)" : null);
        first = false;
      });
    });

    // Usual route: casing, then segments coloured by traffic; delays beside the shield.
    out += line(joined(m.route), "#05070d", 20);
    m.route.forEach(function (r) {
      out += line(r.path, STATUS[r.status], 10);
      var p = along(r.path, SHIELD_AT[r.road] || 0.5);
      labels += shield(r.road, p[0], p[1]);
      if (r.delayMinutes > 0) {
        var text = "+" + r.delayMinutes + " min";
        labels += pill(text, p[0] - shieldWidth(r.road) / 2 - 8 - pillWidth(text) / 2, p[1], r.delayMinutes >= 10 ? "rgba(150,30,25,.95)" : null);
      }
    });
    out += labels;

    m.events.filter(function (e) { return e.kind === "incident" || e.kind === "roadworks"; }).forEach(function (e) {
      var seg = m.route.filter(function (r) { return r.road === e.road; })[0];
      if (!seg) return;
      var p = along(seg.path, e.kind === "incident" ? 0.72 : 0.3);
      var fill = e.kind === "incident" ? "#ff453a" : "#ff9f0a";
      out += '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="19" fill="' + fill + '" stroke="#05070d" stroke-width="4"/>' +
        '<text x="' + p[0] + '" y="' + (p[1] + 9) + '" text-anchor="middle" font-size="26" font-weight="800" fill="#fff">!</text>';
    });

    var start = m.route[0].path[0];
    var last = m.route[m.route.length - 1].path;
    var end = last[last.length - 1];
    out += endpoint(start, "Thuis", "right") + endpoint(end, "Werk", "below");
    return '<svg class="route-map" viewBox="0 0 ' + W + " " + HEIGHT + '" role="img" aria-label="Gesimuleerde kaart van de route naar je werk">' + out + "</svg>";
  }

  function endpoint(p, label, side) {
    var px = x(p[0]);
    var py = y(p[1]);
    var below = side === "below";
    return '<circle cx="' + px + '" cy="' + py + '" r="13" fill="#fff" stroke="#05070d" stroke-width="5"/>' +
      '<text class="endpoint" x="' + (below ? px : px + 24) + '" y="' + (below ? py + 46 : py + 9) + '" text-anchor="' + (below ? "middle" : "start") + '">' + esc(label) + "</text>";
  }

  H.map = { render: render, shield: shield };
})((window.Habiwise = window.Habiwise || {}));
