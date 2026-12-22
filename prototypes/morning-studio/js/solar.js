/*
 * Solar production for the studio screens. Habiwise (Python) has already
 * modelled the gross production of the configured installation; this file only
 * adds up what the snapshot holds, re-checks it against the clock and words it
 * in Dutch. It never calculates physics and never fills a gap: an interval
 * without a weather forecast stays empty. Elapsed hours of today are model
 * estimates from the same weather request, not measurements.
 */
(function (H) {
  "use strict";

  var SLICE = 10 * 60000;
  var HOUR = 3600000;
  // Below this the day is "hardly any production"; a few watt-hours are not worth a figure.
  var HARDLY_WH = 100;
  var HARDLY_PEAK_W = 50;

  function parts(ms, zone) { return H.briefing.zoneParts(ms, zone); }
  function dateKey(ms, zone) { return parts(ms, zone).date; }
  function isoOf(key) {
    var s = String(key);
    return s.slice(0, 4) + "-" + s.slice(4, 6) + "-" + s.slice(6, 8);
  }
  function hm(ms, zone) {
    var p = parts(ms, zone);
    return String(p.h).padStart(2, "0") + ":" + String(p.m).padStart(2, "0");
  }

  function decimal(x) { return H.nl.decimal(x); }
  // W below one kilowatt, kW above; Wh below one kilowatt-hour, kWh above.
  function power(w) {
    if (w >= 1000) return decimal(Math.round(w / 100) / 10) + " kW";
    return Math.round(w >= 100 ? Math.round(w / 10) * 10 : w) + " W";
  }
  function energy(wh) {
    if (wh >= 1000) return decimal(Math.round(wh / 100) / 10) + " kWh";
    return Math.round(wh >= 100 ? Math.round(wh / 10) * 10 : wh) + " Wh";
  }
  // Axis scale: a round upper bound in W or kW.
  function niceMax(w) {
    var steps = [100, 200, 500, 1000, 2000, 3000, 5000, 10000, 20000, 50000];
    for (var i = 0; i < steps.length; i++) if (w <= steps[i]) return steps[i];
    return Math.ceil(w / 10000) * 10000;
  }

  function hoursOf(block) {
    return block.hourly.map(function (h) {
      return {
        startMs: Date.parse(h.start),
        endMs: Date.parse(h.end),
        state: h.state,
        reason: h.reason || null,
        powerW: h.powerW === undefined ? null : h.powerW,
        energyWh: h.energyWh === undefined ? null : h.energyWh,
        clearW: h.clearSkyPowerW,
        slices: h.slicesWh || null,
      };
    });
  }

  function dayEntry(block, key) {
    var iso = isoOf(key);
    return block.days.filter(function (d) { return d.date === iso; })[0] || null;
  }

  /**
   * view(block, nowMs, zone) -> null when no installation is configured (the
   * screens then show nothing), else { status, ... }. `status` is real, stale
   * or unavailable; an unavailable view carries only `reason`.
   */
  function view(block, nowMs, zone) {
    if (!block || block.reason === "not-configured") return null;
    if (block.provenance === "unavailable" || !block.hourly) {
      return { status: "unavailable", reason: block.reason || "not-refreshed" };
    }
    var hours = hoursOf(block);
    if (!hours.some(function (h) { return h.endMs > nowMs; })) return { status: "unavailable", reason: "expired" };
    var status = block.provenance;
    if (status === "real" && block.freshUntil && nowMs > Date.parse(block.freshUntil)) status = "stale";

    var today = dateKey(nowMs, zone);
    var remainingWh = 0;
    var remainingUnknown = false;
    var peak = null;
    hours.forEach(function (h) {
      var wh = 0;
      var ms = 0;
      var unknownHere = false;
      for (var k = 0; k < 6; k++) {
        var start = h.startMs + k * SLICE;
        var end = start + SLICE;
        if (end <= nowMs || dateKey(start + SLICE / 2, zone) !== today) continue;
        var fraction = Math.min(1, (end - Math.max(start, nowMs)) / SLICE);
        if (h.state === "unknown") unknownHere = true;
        else if (h.slices) wh += h.slices[k] * fraction;
        ms += fraction * SLICE;
      }
      if (unknownHere) remainingUnknown = true;
      remainingWh += wh;
      if (h.state === "estimated" && ms > 0) {
        var meanW = wh / (ms / HOUR);
        if (!peak || meanW > peak.powerW) {
          var from = Math.max(h.startMs, nowMs);
          peak = { powerW: meanW, atMs: Math.round((from + h.endMs) / 2 / HOUR) * HOUR };
        }
      }
    });

    var dayToday = dayEntry(block, today);
    // The next local date, whatever the length of today (DST).
    var tomorrowKey = today;
    for (var step = 1; step <= 30 && tomorrowKey === today; step++) tomorrowKey = dateKey(nowMs + step * HOUR, zone);
    var dayTomorrow = dayEntry(block, tomorrowKey);
    return {
      status: status,
      today: today,
      hours: hours,
      remainingWh: remainingWh,
      remainingComplete: !remainingUnknown,
      peak: peak && peak.powerW >= 0.5 ? peak : null,
      fullDayWh: dayToday && dayToday.complete ? dayToday.fullDayWh : null,
      tomorrowWh: dayTomorrow && dayTomorrow.complete ? dayTomorrow.fullDayWh : null,
      asOf: block.retrievedAt,
      source: block.source,
    };
  }

  /**
   * summary(view, zone) -> { tone, lines[] }: Dutch statements for the Weer
   * scene. Lines are plain text; the caller escapes them.
   */
  function summary(v, zone) {
    var lines = [];
    var known = v.remainingWh;
    if (!v.remainingComplete) {
      lines.push("Voor een deel van vandaag ontbreekt een weersverwachting");
      if (known >= 1) lines.push("Voor de bekende uren ongeveer " + energy(known));
    } else if (known < 0.5) {
      lines.push("Vandaag geen opwekking meer verwacht");
      if (v.tomorrowWh !== null && v.tomorrowWh !== undefined) lines.push("Morgen ongeveer " + energy(v.tomorrowWh) + " verwacht");
    } else if (known < HARDLY_WH && (!v.peak || v.peak.powerW < HARDLY_PEAK_W)) {
      lines.push("Nauwelijks zonneopbrengst verwacht");
    } else {
      if (v.peak) lines.push("Meeste zonneopbrengst rond " + hm(v.peak.atMs, zone) + " (" + power(v.peak.powerW) + ")");
      lines.push("Vandaag nog ongeveer " + energy(known) + " verwacht");
    }
    var tomorrowShown = lines.length === 2 && known < 0.5 && v.remainingComplete;
    if (!tomorrowShown && v.fullDayWh !== null && v.fullDayWh !== undefined) lines.push("Hele dag ongeveer " + energy(v.fullDayWh) + " (berekend)");
    return lines;
  }

  /**
   * chart(view, startMs, endMs) -> what the Thuis chart draws on the shared axis:
   * hourly bars, a clear-sky reference, unknown spans and the vertical scale.
   */
  function chart(v, startMs, endMs, zone) {
    var bars = [];
    var unknown = [];
    var maxW = 0;
    v.hours.forEach(function (h) {
      if (h.endMs <= startMs || h.startMs >= endMs) return;
      if (h.state === "unknown") { unknown.push(h); return; }
      bars.push(h);
      maxW = Math.max(maxW, h.powerW || 0);
    });
    // Expected energy inside exactly this window (not the calendar day): ten-minute
    // slices, cut at the window edges. Unknown hours make the total partial.
    var windowWh = 0;
    var partial = false;
    v.hours.forEach(function (h) {
      for (var k = 0; k < 6; k++) {
        var a = h.startMs + k * SLICE;
        var b = a + SLICE;
        var overlap = Math.min(b, endMs) - Math.max(a, startMs);
        if (overlap <= 0) continue;
        if (h.state === "unknown") partial = true;
        else if (h.slices) windowWh += h.slices[k] * (overlap / SLICE);
      }
    });
    var anyPower = bars.some(function (h) { return h.powerW > 0.5; });
    var firstUnknown = unknown.length ? Math.min.apply(null, unknown.map(function (h) { return h.startMs; })) : null;
    return {
      windowWh: windowWh, partial: partial,
      bars: bars, unknown: unknown, scaleW: niceMax(Math.max(maxW, 100)), anyPower: anyPower,
      unknownFromMs: firstUnknown === null ? null : Math.max(firstUnknown, startMs),
      zone: zone,
    };
  }

  var REASON = {
    "not-refreshed": "De zonneverwachting wacht op een weersverwachting.",
    "missing-snapshot": "De zonneverwachting wacht op een weersverwachting.",
    expired: "De weersverwachting is verlopen; er is geen zonneverwachting.",
    "weather-expired": "De weersverwachting is verlopen; er is geen zonneverwachting.",
    "home-changed": "De weersverwachting hoort bij een andere woning.",
    simulated: "Zonneopbrengst wordt alleen uit echte weersverwachtingen berekend.",
    "weather-unreadable": "De opgeslagen weersverwachting is onleesbaar.",
    "weather-without-irradiance": "Deze weersverwachting bevat geen straling; vernieuw de gegevens.",
    "missing-coordinates": "Zonnetijden zijn nog niet beschikbaar.",
    "missing-home": "Er is nog geen woning ingesteld.",
  };
  function reasonText(reason) { return REASON[reason] || "De zonneverwachting is niet beschikbaar."; }

  H.solar = { niceMax: niceMax, reasonText: reasonText, view: view, summary: summary, chart: chart, power: power, energy: energy, hm: hm };
})((window.Habiwise = window.Habiwise || {}));
