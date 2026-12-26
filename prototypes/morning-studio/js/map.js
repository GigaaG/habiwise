/*
 * Route drawing for the traffic scene, drawn locally as SVG.
 *
 * The geometry is the true shape and scale of the route, with north up. The
 * snapshot holds metres east and north of the middle of the routes, not
 * latitude and longitude, so this file never sees an address. When the snapshot
 * carries the shared base map (basemap.js, kilometres around the same origin) it
 * is drawn under the route with the same projection, so roads, water and place
 * names line up with the route. The studio loads no images and makes no requests
 * (see the Content Security Policy in index.html). Without a base map, a thin
 * grid and a scale bar give the distances instead.
 *
 * HERE's Platform Terms allow layering non-HERE content with HERE results for
 * display when both sources are attributed; the map says so (docs/commute.md).
 * The demonstration scenarios use fictional routes and no base map, and say so
 * beside the map. A native tvOS client can draw the same geometry on a MapKit
 * map and anchor it itself from its own private configuration.
 */
(function (H) {
  "use strict";

  var W = 640;
  var HEIGHT = 760;
  var PAD = 96;
  var STEPS = [500, 1000, 2000, 5000, 10000, 20000, 50000, 100000];
  var STATUS = { free: "#30d158", busy: "#ff9f0a", jam: "#ff453a" };
  var ALT_COLOR = "rgba(190, 205, 235, 0.7)";
  var MARKER = { incident: "#ff453a", roadworks: "#ff9f0a", reported: "#ff9f0a" };

  function esc(text) {
    return String(text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function bounds(routes) {
    var b = { minX: Infinity, maxX: -Infinity, minY: Infinity, maxY: -Infinity };
    routes.forEach(function (r) {
      r.path.forEach(function (p) {
        b.minX = Math.min(b.minX, p[0]); b.maxX = Math.max(b.maxX, p[0]);
        b.minY = Math.min(b.minY, p[1]); b.maxY = Math.max(b.maxY, p[1]);
      });
    });
    return b;
  }

  function kilometres(metres) {
    return metres >= 1000 ? String(metres / 1000).replace(".", ",") + " km" : metres + " m";
  }

  function line(points, stroke, width, extra) {
    return '<polyline points="' + points + '" fill="none" stroke="' + stroke + '" stroke-width="' + width +
      '" stroke-linecap="round" stroke-linejoin="round"' + (extra || "") + "/>";
  }

  function marker(p, kind) {
    var fill = MARKER[kind] || MARKER.reported;
    return '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="19" fill="' + fill + '" stroke="#05070d" stroke-width="4"/>' +
      '<text x="' + p[0].toFixed(1) + '" y="' + (p[1] + 9).toFixed(1) + '" text-anchor="middle" font-size="26" font-weight="800" fill="#fff">!</text>';
  }

  function endpoint(p, label, below) {
    return '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="13" fill="#fff" stroke="#05070d" stroke-width="5"/>' +
      '<text class="endpoint" x="' + (below ? p[0] : p[0] + 24).toFixed(1) + '" y="' + (below ? p[1] + 46 : p[1] + 9).toFixed(1) +
      '" text-anchor="' + (below ? "middle" : "start") + '">' + esc(label) + "</text>";
  }

  /** render(mobility) -> SVG markup for mobility.map and the journey's traffic tone. */
  function render(m) {
    var map = m.map;
    var label = map && map.fictional ? "Fictieve route in een demonstratie" : "Route naar je werk, noord boven";
    if (!map || !map.routes.length || !map.routes[0].path.length) {
      return '<svg class="route-map" viewBox="0 0 ' + W + " " + HEIGHT + '" role="img" aria-label="Geen routegeometrie beschikbaar">' +
        '<rect width="' + W + '" height="' + HEIGHT + '" fill="#1a2230"/>' +
        '<text class="place" x="' + W / 2 + '" y="' + HEIGHT / 2 + '" text-anchor="middle">Geen routegeometrie beschikbaar</text></svg>';
    }
    var b = bounds(map.routes);
    var spanX = Math.max(b.maxX - b.minX, 200);
    var spanY = Math.max(b.maxY - b.minY, 200);
    var k = Math.min((W - 2 * PAD) / spanX, (HEIGHT - 2 * PAD) / spanY);
    var cx = (b.minX + b.maxX) / 2;
    var cy = (b.minY + b.maxY) / 2;
    function px(p) { return [W / 2 + (p[0] - cx) * k, HEIGHT / 2 - (p[1] - cy) * k]; }
    function pts(path) { return path.map(function (p) { var q = px(p); return q[0].toFixed(1) + "," + q[1].toFixed(1); }).join(" "); }

    var step = STEPS.filter(function (s) { return s * k >= 110; })[0] || STEPS[STEPS.length - 1];
    var base = map.base || null;
    function projectKm(x, y) { return px([x * 1000, y * 1000]); }
    var out;
    if (base) {
      out = H.basemap.layers(base, projectKm, [0, 0, W, HEIGHT]) + H.basemap.labels(base, projectKm, { bounds: [W, HEIGHT] });
    } else {
      out = '<rect width="' + W + '" height="' + HEIGHT + '" fill="#1a2230"/>';
      // Grid in whole kilometres relative to the middle of the drawing.
      var x0 = Math.ceil((cx - W / 2 / k) / step) * step;
      var y0 = Math.ceil((cy - HEIGHT / 2 / k) / step) * step;
      for (var gx = x0; px([gx, 0])[0] < W; gx += step) out += line(px([gx, 0])[0].toFixed(1) + ",0 " + px([gx, 0])[0].toFixed(1) + "," + HEIGHT, "rgba(255,255,255,.07)", 2);
      for (var gy = y0; px([0, gy])[1] > 0; gy += step) out += line("0," + px([0, gy])[1].toFixed(1) + " " + W + "," + px([0, gy])[1].toFixed(1), "rgba(255,255,255,.07)", 2);
    }

    var delay = m.journey.delayMinutes;
    var status = delay !== null && delay >= 20 ? "jam" : delay !== null && delay > 8 ? "busy" : "free";
    map.routes.filter(function (r) { return r.role !== "mine"; }).forEach(function (r) {
      out += line(pts(r.path), ALT_COLOR, 7, ' stroke-dasharray="1 13"');
    });
    var mine = map.routes[0];
    out += line(pts(mine.path), "#05070d", 20) + line(pts(mine.path), STATUS[status], 10);
    map.markers.forEach(function (e) { out += marker(px(e.at), e.kind); });
    out += endpoint(px(mine.path[0]), "Thuis", false) + endpoint(px(mine.path[mine.path.length - 1]), "Werk", true);

    // Scale bar and north arrow. The scale sits above the attribution line, which keeps the
    // bottom edge to itself so that it stays readable whatever its length.
    var SCALE_Y = HEIGHT - 58;
    var bar = step * k;
    out += '<g class="scale"><polyline points="30,' + (SCALE_Y - 10) + " 30," + SCALE_Y + " " + (30 + bar).toFixed(1) + "," + SCALE_Y + " " + (30 + bar).toFixed(1) + "," + (SCALE_Y - 10) +
      '" fill="none" stroke="#fff" stroke-width="3"/><text x="' + (30 + bar / 2).toFixed(1) + '" y="' + (SCALE_Y - 20) + '" text-anchor="middle" font-size="22" fill="#fff">' + kilometres(step) + "</text></g>";
    out += '<g class="north"><polygon points="' + (W - 40) + ",32 " + (W - 52) + ",62 " + (W - 28) + ',62" fill="#fff"/><text x="' + (W - 40) + '" y="92" text-anchor="middle" font-size="22" fill="#fff">N</text></g>';
    out += '<text class="bm-attr" x="' + (W - 14) + '" y="' + (HEIGHT - 14) + '" text-anchor="end">Route: © HERE' + (base ? " · " + esc(H.basemap.attribution(base)) : "") + "</text>";
    return '<svg class="route-map" viewBox="0 0 ' + W + " " + HEIGHT + '" role="img" aria-label="' + esc(label) + '">' + out + "</svg>";
  }

  H.map = { render: render };
})((window.Habiwise = window.Habiwise || {}));
