/* Where panels would lie on a roof face: an illustration, not a design.
   Pure geometry on ground metres, so it can be checked outside the page. */
"use strict";
(() => {
  const WIDTH = 1.13;
  const LENGTH = 1.76;
  const GAP = 0.04;
  const EDGE = 0.2;

  const inside = ([x, y], polygon) => polygon.reduce((result, [x1, y1], i) => {
    const [x2, y2] = polygon[(i + 1) % polygon.length];
    return (y1 > y) !== (y2 > y) && x < x1 + (y - y1) / (y2 - y1) * (x2 - x1) ? !result : result;
  }, false);

  /* `polygon` is [[east, north]] in metres; azimuth is the downslope direction.
     `scale` draws smaller panels, for a count that would not fit otherwise.
     Returns the largest set of rectangles (four [east, north] corners each)
     found, ordered from the middle of the face outwards, so that any first few
     of them form one group. */
  function layout(polygon, azimuth, tilt, scale = 1) {
    const a = azimuth * Math.PI / 180;
    const across = [Math.cos(a), -Math.sin(a)];
    const down = [Math.sin(a), Math.cos(a)];
    const local = polygon.map(([e, n]) => [e * across[0] + n * across[1], e * down[0] + n * down[1]]);
    const world = ([u, v]) => [u * across[0] + v * down[0], u * across[1] + v * down[1]];
    const us = local.map((p) => p[0]);
    const vs = local.map((p) => p[1]);
    // Seen from above a sloped panel is shorter than it is.
    const squeeze = Math.max(Math.cos(tilt * Math.PI / 180), 0.15);
    const flat = tilt < 12;
    let best = [];
    for (const [w, l] of [[WIDTH, LENGTH], [LENGTH, WIDTH]].map((size) => size.map((side) => side * scale))) {
      const height = l * squeeze;
      const stepV = height + (flat ? l * 0.45 : GAP);
      for (let du = 0; du < 4; du += 1) {
        for (let dv = 0; dv < 4; dv += 1) {
          const found = [];
          for (let v = Math.min(...vs) + EDGE + dv * stepV / 4; v + height <= Math.max(...vs); v += stepV) {
            for (let u = Math.min(...us) + EDGE + du * (w + GAP) / 4; u + w <= Math.max(...us); u += w + GAP) {
              const corners = [[u, v], [u + w, v], [u + w, v + height], [u, v + height]];
              if (corners.every((c) => inside(c, local))) found.push(corners.map(world));
            }
          }
          if (found.length > best.length) best = found;
        }
      }
    }
    const middle = (ring) => ring.reduce((a, [e, n]) => [a[0] + e / ring.length, a[1] + n / ring.length], [0, 0]);
    const [ce, cn] = middle(polygon);
    const away = (panel) => { const [e, n] = middle(panel); return Math.hypot(e - ce, n - cn); };
    return best.sort((x, y) => away(x) - away(y));
  }
  window.PANELS = { layout };
})();
