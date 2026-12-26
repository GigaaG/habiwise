/*
 * The shared map background of the Weer and Onderweg scenes.
 *
 * The snapshot carries a composed base map: land, woods, built-up area, water,
 * railways, road classes and labels in kilometres east and north of a local
 * origin (see src/habiwise/basemap.py). This file only draws it, as SVG, with a
 * `project(xKm, yKm)` function supplied by the scene, so the radar raster, the
 * route and the markers use exactly the same coordinates. It is restrained on
 * purpose: land and water, thin roads, quiet names. The scene's own data stays
 * the focus. Nothing here is requested from a provider; no coordinates exist.
 */
(function (H) {
  "use strict";

  function esc(text) {
    return String(text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function points(path, project) {
    return path.map(function (p) { var q = project(p[0], p[1]); return q[0].toFixed(1) + "," + q[1].toFixed(1); }).join(" ");
  }

  // A polygon is its outer ring followed by its holes (islands, lakes). One path
  // with the even-odd rule keeps the holes open.
  function areas(list, project, cls) {
    return list.map(function (rings) {
      var d = rings.map(function (ring) { return "M" + points(ring, project) + "Z"; }).join("");
      return '<path class="' + cls + '" fill-rule="evenodd" d="' + d + '"/>';
    }).join("");
  }

  function lines(list, project, cls) {
    return list.map(function (line) { return '<polyline class="' + cls + '" points="' + points(line, project) + '"/>'; }).join("");
  }

  /** Land, water, railways and roads, bottom to top. `box` is the pixel rectangle that shows the sea. */
  function layers(base, project, box) {
    var out = '<rect class="bm-sea" x="' + box[0] + '" y="' + box[1] + '" width="' + box[2] + '" height="' + box[3] + '"/>';
    if (!base) return out;
    var a = base.areas;
    var l = base.lines;
    out += areas(a.land, project, "bm-land") + areas(a.wood, project, "bm-wood") + areas(a.urban, project, "bm-urban") + areas(a.sea, project, "bm-ocean") + areas(a.water, project, "bm-water");
    out += lines(l.rail, project, "bm-rail");
    out += lines(l.regional, project, "bm-road bm-regional");
    out += lines(l.main, project, "bm-road bm-main");
    out += lines(l.motorway, project, "bm-road bm-motorway");
    return out;
  }

  function shield(text, x, y) {
    var w = 18 + text.length * 12.5;
    return '<g class="bm-shield"><rect x="' + (x - w / 2).toFixed(1) + '" y="' + (y - 15).toFixed(1) + '" width="' + w.toFixed(1) + '" height="30" rx="8"/><text x="' + x.toFixed(1) + '" y="' + (y + 7).toFixed(1) + '" text-anchor="middle">' + esc(text) + "</text></g>";
  }

  /**
   * Names and road numbers, drawn above the scene's own data. Labels are placed in rank order
   * and never overlap each other, the view's edge or `opts.avoid` (boxes [x0, y0, x1, y1] for the
   * home marker, badge and scale). A place name that collides above its dot tries below it first;
   * anything that still collides is left out, because a missing name costs less than a tangle.
   */
  function labels(base, project, opts) {
    if (!base) return "";
    opts = opts || {};
    var taken = (opts.avoid || []).slice();
    var edge = opts.bounds ? 4 : 0;
    function free(box) {
      if (opts.bounds && (box[0] < edge || box[1] < edge || box[2] > opts.bounds[0] - edge || box[3] > opts.bounds[1] - edge)) return false;
      return taken.every(function (t) { return box[2] < t[0] || box[0] > t[2] || box[3] < t[1] || box[1] > t[3]; });
    }
    function claim(box) { taken.push(box); }
    var out = "";
    // Road numbers and places first: they carry more meaning than a lake's name.
    base.labels.roads.forEach(function (r) {
      var p = project(r.x, r.y), w = 18 + r.text.length * 12.5;
      var box = [p[0] - w / 2, p[1] - 15, p[0] + w / 2, p[1] + 15];
      if (!free(box)) return;
      claim(box);
      out += shield(r.text, p[0], p[1]);
    });
    base.labels.places.forEach(function (c) {
      var p = project(c.x, c.y), w = c.name.length * 12.8;
      var above = [p[0] - w / 2, p[1] - 33, p[0] + w / 2, p[1] - 3];
      var below = [p[0] - w / 2, p[1] + 5, p[0] + w / 2, p[1] + 35];
      var dot = [p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4];
      var box = free(above) ? above : free(below) ? below : null;
      if (!box || !free(dot)) return;
      claim(box); claim(dot);
      var y = box === above ? p[1] - 9 : p[1] + 26;
      out += '<g class="bm-place"><circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="3.2"/><text x="' + p[0].toFixed(1) + '" y="' + y.toFixed(1) + '" text-anchor="middle">' + esc(c.name) + "</text></g>";
    });
    base.labels.water.forEach(function (w) {
      var p = project(w.x, w.y), width = w.name.length * 12.5;
      var box = [p[0] - width / 2, p[1] - 22, p[0] + width / 2, p[1] + 6];
      if (!free(box)) return;
      claim(box);
      out += '<text class="bm-water-name" x="' + p[0].toFixed(1) + '" y="' + p[1].toFixed(1) + '" text-anchor="middle">' + esc(w.name) + "</text>";
    });
    return out;
  }

  function attribution(base) {
    return base ? esc(base.attribution) : "";
  }

  H.basemap = { layers: layers, labels: labels, attribution: attribution };
})((window.Habiwise = window.Habiwise || {}));
