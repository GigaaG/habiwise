/*
 * Morning briefing model: turns scenario inputs (and an optional local data
 * snapshot) into a presentation-neutral briefing object.
 *
 * Nothing here touches the DOM. The output is plain data with English keys,
 * ISO-8601 instants, explicit units and enum strings, so a native SwiftUI
 * client can decode the same shape with Codable. See docs/morning-studio.md.
 */
(function (H) {
  "use strict";

  var SCHEMA = "habiwise.morning-briefing";
  var VERSION = "0.1.0";
  var DAY = 24 * 60;

  // ---- time helpers (local minutes since midnight) -------------------------
  function toMin(hhmm) {
    var parts = hhmm.split(":");
    return Number(parts[0]) * 60 + Number(parts[1]);
  }
  function fromMin(m) {
    var v = ((Math.round(m) % DAY) + DAY) % DAY;
    return String(Math.floor(v / 60)).padStart(2, "0") + ":" + String(v % 60).padStart(2, "0");
  }
  function ceilTo(m, step) { return Math.ceil(m / step) * step; }
  function iso(date, hhmm, offset) { return date + "T" + hhmm + ":00" + offset; }
  function round2(x) { return Math.round(x * 100) / 100; }

  // ---- provenance -----------------------------------------------------------
  function simulated(source, asOf) {
    return { status: "simulated", source: source, asOf: asOf || null };
  }

  // ---- energy ---------------------------------------------------------------
  // Cost of running an appliance whose energy is spread evenly over its run.
  function runCost(prices, startMin, durationMin, kwh) {
    var perMinute = kwh / durationMin;
    var cost = 0;
    for (var m = startMin; m < startMin + durationMin; m++) {
      cost += prices[Math.min(23, Math.floor(m / 60))] * perMinute;
    }
    return cost;
  }

  function cheapestStart(prices, earliest, latestStart, durationMin, kwh, avoid) {
    var best = null;
    for (var s = earliest; s <= latestStart; s += 15) {
      // Avoid running two heavy appliances at the same time.
      if (avoid && s < avoid.end && s + durationMin > avoid.start) continue;
      var c = runCost(prices, s, durationMin, kwh);
      if (best === null || c < best.cost - 1e-9) best = { start: s, cost: c };
    }
    return best;
  }

  function dishwasherAdvice(s, nowMin) {
    var d = s.appliances.dishwasher;
    var prices = s.energy.today;
    var earliest = ceilTo(nowMin, 15);
    var readyBefore = toMin(d.readyBefore);
    var latestStart = readyBefore - d.durationMinutes;
    var beforeDinner = latestStart >= earliest;
    // Daily operation is required: optimize within today, preferring dinner.
    if (!beforeDinner) latestStart = DAY - d.durationMinutes;
    var best = cheapestStart(prices, earliest, latestStart, d.durationMinutes, d.energyKwh);
    var nowCost = runCost(prices, earliest, d.durationMinutes, d.energyKwh);
    var savings = nowCost - best.cost;
    var params = {
      startAt: fromMin(best.start),
      finishAt: fromMin(best.start + d.durationMinutes),
      readyBefore: d.readyBefore,
      beforeDinner: beforeDinner,
      savingsEur: round2(savings),
      costEur: round2(best.cost),
      energyKwh: d.energyKwh,
    };
    var meaningful = savings >= 0.05;
    return {
      id: "dishwasher",
      kind: meaningful ? "dishwasher-delay" : "dishwasher-anytime",
      tone: "good",
      symbol: "dishwasher",
      certainty: "known",
      params: params,
      reason: { kind: "published-tariffs", params: { window: [fromMin(earliest), d.readyBefore] } },
      window: { start: best.start, end: best.start + d.durationMinutes },
    };
  }

  function washerAdvice(s, nowMin, avoid) {
    var w = s.appliances.washer;
    if (!w.pending) return null;
    var prices = s.energy.today;
    var earliest = ceilTo(nowMin, 15);
    var latestStart = toMin(w.latestFinish) - w.durationMinutes;
    var today = cheapestStart(prices, earliest, latestStart, w.durationMinutes, w.energyKwh, avoid) ||
      cheapestStart(prices, earliest, latestStart, w.durationMinutes, w.energyKwh);
    var todayRate = today.cost / w.energyKwh;
    var tomorrow = s.energy.tomorrow;
    var params = {
      startAt: fromMin(today.start),
      finishAt: fromMin(today.start + w.durationMinutes),
      tomorrowStatus: tomorrow.status,
    };
    if (tomorrow.status === "estimated") {
      var benefit = (todayRate - tomorrow.cheapestBlockEurPerKwh) * w.energyKwh;
      var relative = (todayRate - tomorrow.cheapestBlockEurPerKwh) / todayRate;
      params.benefitEur = round2(Math.max(0, benefit));
      params.driver = tomorrow.driver;
      // Postpone only when the expected benefit is meaningful in money and share.
      if (benefit >= 0.2 && relative >= 0.3) {
        return {
          id: "washer", kind: "washer-postpone", tone: "info", symbol: "washer",
          certainty: "expected", params: params,
          reason: { kind: "estimated-tariffs", params: { driver: tomorrow.driver, publishedAround: "13:00" } },
        };
      }
    }
    return {
      id: "washer", kind: "washer-today", tone: "good", symbol: "washer",
      certainty: "known", params: params,
      reason: { kind: "small-benefit", params: { benefitEur: params.benefitEur || 0 } },
    };
  }

  function wasteAdvice(s, nowMin) {
    return s.waste
      .filter(function (w) { return w.collectionDate === s.date && nowMin < toMin(w.outBy); })
      .map(function (w) {
        return {
          id: "waste-" + w.stream, kind: "waste-out", tone: "caution", symbol: "waste",
          certainty: "known",
          params: { stream: w.stream, label: w.label, container: w.container, outBy: w.outBy, minutesLeft: toMin(w.outBy) - nowMin },
          reason: { kind: "collection-today", params: {} },
        };
      });
  }

  // ---- weather --------------------------------------------------------------
  function upcoming(hourly, nowMin, hours) {
    var start = Math.floor(nowMin / 60);
    return hourly.filter(function (h) { return h.hour >= start && h.hour < start + hours; });
  }

  function clothingAdvice(s) {
    var w = s.weather;
    var f = w.feelsLikeC;
    var level = f <= -5 ? "arctic" : f <= 2 ? "winter" : f <= 8 ? "warm" : f <= 14 ? "light" : "none";
    var wet = upcoming(w.hourly, toMin(s.time), 3).some(function (h) { return h.precipitationMm >= 0.3; });
    var extras = [];
    if (f <= 3) extras.push("gloves");
    if (f <= 0) extras.push("hat");
    if (w.windBft >= 5 || f <= -3) extras.push("scarf");
    if (wet) extras.push("waterproof");
    return {
      id: "clothing", kind: "clothing", tone: "info", symbol: "jacket", certainty: "expected",
      params: { level: level, extras: extras, feelsLikeC: f, windBft: w.windBft, windDirection: w.windDirection },
      reason: { kind: "feels-like", params: { feelsLikeC: f } },
    };
  }

  function rainAdvice(s) {
    var hours = upcoming(s.weather.hourly, toMin(s.time), 10).filter(function (h) {
      return h.precipitationMm >= 0.3 && h.precipitationProbability >= 50;
    });
    if (!hours.length) return null;
    var windy = s.weather.windBft >= 6;
    return {
      id: "rain", kind: windy ? "raincoat" : "umbrella", tone: "caution",
      symbol: windy ? "raincoat" : "umbrella", certainty: "expected",
      params: {
        from: fromMin(hours[0].hour * 60),
        until: fromMin((hours[hours.length - 1].hour + 1) * 60),
        maxMm: Math.max.apply(null, hours.map(function (h) { return h.precipitationMm; })),
        windBft: s.weather.windBft,
      },
      reason: { kind: windy ? "wind-and-rain" : "rain-expected", params: {} },
    };
  }

  function frostAdvice(s) {
    var road = s.road;
    var frost = s.weather.minC <= 0 || (road && road.surfaceTemperatureC <= 0);
    if (!frost) return null;
    var driving = s.workLocation === "office";
    return {
      id: "frost", kind: "frost", tone: road && road.slipperyRisk === "high" ? "alert" : "caution",
      symbol: "frost", certainty: road ? "known" : "expected",
      params: {
        minC: s.weather.minC,
        surfaceTemperatureC: road ? road.surfaceTemperatureC : null,
        slipperyRisk: road ? road.slipperyRisk : "possible",
        scrapeMinutes: driving ? 10 : null,
      },
      reason: { kind: "road-surface", params: {} },
    };
  }

  function outdoorAdvice(s) {
    var w = s.weather;
    var nowMin = toMin(s.time);
    var advice = [];
    var raining = w.nowcast[0] > 0.1;
    if (raining) {
      var dryIndex = w.nowcast.findIndex(function (mm) { return mm <= 0.1; });
      if (dryIndex > 0) {
        advice.push({
          id: "dry-from", kind: "dry-from", tone: "info", symbol: "rain-ends", certainty: "expected",
          params: { at: fromMin(ceilTo(nowMin + dryIndex * 5, 5)) },
          reason: { kind: "nowcast", params: {} },
        });
      }
    }
    var rise = toMin(s.solar.sunrise);
    var set = toMin(s.solar.sunset);
    var best = null;
    var run = null;
    w.hourly.forEach(function (h) {
      var start = h.hour * 60;
      var dry = h.precipitationMm === 0 && h.precipitationProbability < 30;
      var light = start >= rise - 30 && start + 60 <= set + 15 && start >= nowMin - 30;
      if (dry && light) {
        run = run ? { start: run.start, end: start + 60, warmest: Math.max(run.warmest, h.temperatureC) }
          : { start: start, end: start + 60, warmest: h.temperatureC };
        if (!best || run.end - run.start > best.end - best.start ||
            (run.end - run.start === best.end - best.start && run.warmest > best.warmest)) best = run;
      } else {
        run = null;
      }
    });
    if (best) {
      // Suggest the warmest part of the longest dry daylight stretch.
      var peak = w.hourly.filter(function (h) { return h.hour * 60 >= best.start && h.hour * 60 < best.end; })
        .reduce(function (a, b) { return b.temperatureC > a.temperatureC ? b : a; });
      var from = Math.max(best.start, peak.hour * 60 - 60);
      var until = Math.min(best.end, from + 150);
      advice.push({
        id: "outdoor", kind: "outdoor-window", tone: "good", symbol: "walk", certainty: "expected",
        params: { from: fromMin(from), until: fromMin(until), temperatureC: peak.temperatureC },
        reason: { kind: "dry-daylight", params: {} },
      });
    }
    return advice;
  }

  function atmosphere(s, nowMin) {
    var rise = toMin(s.solar.sunrise);
    var phase = nowMin < rise - 40 ? "night" : nowMin < rise + 50 ? "dawn" : "day";
    var c = s.weather.condition;
    var sky = c === "rain" || c === "heavy-rain" ? "rain"
      : c === "clear" && s.weather.temperatureC <= 0 ? "frost"
      : c === "clear" ? "clear" : "cloudy";
    return { phase: phase, sky: sky, key: phase + "-" + sky };
  }

  // ---- route drawing ----------------------------------------------------------
  // Both the fictional demonstration and the real commute are drawn from local
  // metres (east, north) with north up. The real snapshot already holds metres;
  // the demonstration converts its fictional longitude/latitude points here.
  function projector(paths) {
    var lons = [];
    var lats = [];
    paths.forEach(function (path) { path.forEach(function (p) { lons.push(p[0]); lats.push(p[1]); }); });
    var lon0 = (Math.min.apply(null, lons) + Math.max.apply(null, lons)) / 2;
    var lat0 = (Math.min.apply(null, lats) + Math.max.apply(null, lats)) / 2;
    var k = Math.cos((lat0 * Math.PI) / 180) * 111320;
    return function (p) { return [Math.round((p[0] - lon0) * k), Math.round((p[1] - lat0) * 110540)]; };
  }

  function joinedPath(segments) {
    return segments.reduce(function (all, s) { return all.concat(all.length ? s.path.slice(1) : s.path); }, []);
  }

  // Point at a fraction of a polyline's length.
  function alongPath(path, fraction) {
    var lengths = [];
    var total = 0;
    for (var i = 1; i < path.length; i++) {
      var d = Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]);
      lengths.push(d);
      total += d;
    }
    var target = total * fraction;
    for (var j = 0; j < lengths.length; j++) {
      if (target <= lengths[j] || j === lengths.length - 1) {
        var t = lengths[j] ? Math.min(1, target / lengths[j]) : 0;
        return [path[j][0] + (path[j + 1][0] - path[j][0]) * t, path[j][1] + (path[j + 1][1] - path[j][1]) * t];
      }
      target -= lengths[j];
    }
    return path[0];
  }

  function demoMap(t, alternatives) {
    var mine = joinedPath(t.route);
    var paths = [mine].concat(alternatives.map(function (a) { return joinedPath(a.segments); }));
    var project = projector(paths);
    var local = function (path) { return path.map(project); };
    var markers = [];
    t.events.forEach(function (e) {
      if (e.kind !== "incident" && e.kind !== "roadworks") return;
      var seg = t.route.filter(function (r) { return r.road === e.road; })[0];
      if (!seg) return;
      markers.push({ kind: e.kind === "incident" ? "incident" : "roadworks", at: alongPath(local(seg.path), e.kind === "incident" ? 0.72 : 0.3) });
    });
    return {
      fictional: true,
      routes: paths.map(function (path, i) { return { role: i === 0 ? "mine" : "alternative", path: local(path) }; }),
      markers: markers,
    };
  }

  // ---- mobility -------------------------------------------------------------
  function mobility(s, nowMin, frost, asOf) {
    var t = s.traffic;
    if (!t || s.workLocation !== "office") return null;
    var minutes = t.route.reduce(function (a, r) { return a + r.minutes; }, 0);
    var normal = t.route.reduce(function (a, r) { return a + r.normalMinutes; }, 0);
    var delay = minutes - normal;
    var scrape = frost && frost.params.scrapeMinutes ? frost.params.scrapeMinutes : 0;
    var arriveBy = s.calendar ? toMin(s.calendar.firstCommitment) - 15 : null;
    var worst = Math.max.apply(null, [minutes].concat(t.departures.map(function (d) { return d.minutes; })));
    var latest = arriveBy === null ? null : fromMin(arriveBy - worst - scrape);
    var advice;
    var later = t.departures.filter(function (d) {
      var at = toMin(d.at);
      return at >= nowMin + 30 && d.minutes <= normal + 10 && (arriveBy === null || at + d.minutes <= arriveBy);
    })[0];
    var alternatives = t.alternatives.map(function (a) {
      return { id: a.id, name: a.name, minutes: a.minutes, deltaMinutes: a.minutes - minutes, segments: a.segments, arriveAt: fromMin(nowMin + a.minutes), sooner: minutes - a.minutes };
    }).sort(function (a, b) { return a.minutes - b.minutes; });
    var fastest = alternatives[0];
    var altGain = minutes - fastest.minutes;
    if (delay <= 8) {
      advice = { kind: "leave-relaxed", tone: "good", params: { minutes: minutes, latestDeparture: latest, scrapeMinutes: scrape || null } };
    } else if (delay < 20) {
      advice = { kind: "allow-extra", tone: "caution", params: { extraMinutes: delay, minutes: minutes, latestDeparture: latest, scrapeMinutes: scrape || null } };
    } else if (later) {
      advice = { kind: "work-home-first", tone: "alert", params: { departAt: later.at, minutes: later.minutes, savedMinutes: minutes - later.minutes, arriveAt: fromMin(toMin(later.at) + later.minutes), soonerMinutes: nowMin + minutes - (toMin(later.at) + later.minutes) } };
    } else if (altGain >= 8) {
      advice = { kind: "take-alternative", tone: "caution", params: { route: fastest.name, minutes: fastest.minutes, savedMinutes: altGain } };
    } else {
      advice = { kind: "leave-now", tone: "alert", params: { minutes: minutes, arriveAt: fromMin(nowMin + minutes) } };
    }
    var confirmed = t.events.filter(function (e) { return e.kind === "incident"; });
    advice.id = "departure";
    advice.symbol = advice.kind === "work-home-first" ? "home-office" : "car";
    advice.certainty = "expected";
    advice.reason = {
      kind: confirmed.length ? "confirmed-incident" : delay > 8 ? "busier-than-normal" : "normal-traffic",
      params: { delayMinutes: delay, commitmentAt: s.calendar ? s.calendar.firstCommitment : null },
    };
    var certainty = { incident: "confirmed", roadworks: "planned", congestion: "recurring", suspected: "suspected" };
    var order = { incident: 0, roadworks: 1, congestion: 2, suspected: 3 };
    return {
      provenance: simulated("Gesimuleerde verkeersgegevens", asOf),
      journey: { minutes: minutes, normalMinutes: normal, delayMinutes: delay, arriveIfLeavingNow: fromMin(nowMin + minutes), typicalKnown: true, roads: t.route.map(function (r) { return r.road; }) },
      yourRoute: true,
      later: t.departures.map(function (d) {
        return { minutesAhead: toMin(d.at) - nowMin, departAt: d.at, minutes: d.minutes, arriveAt: fromMin(toMin(d.at) + d.minutes), sooner: (nowMin + minutes) - (toMin(d.at) + d.minutes), sameRoads: null, available: true };
      }).filter(function (d) { return d.minutesAhead > 0; }),
      map: demoMap(t, alternatives),
      route: t.route.map(function (r) { return Object.assign({}, r, { delayMinutes: r.minutes - r.normalMinutes }); }),
      alternatives: alternatives,
      advice: advice,
      events: t.events.slice().sort(function (a, b) { return order[a.kind] - order[b.kind]; })
        .map(function (e) { return Object.assign({ certainty: certainty[e.kind] }, e); }),
      road: s.road ? Object.assign({ provenance: simulated("Gesimuleerde wegdekgegevens", asOf) }, s.road) : null,
    };
  }

  // Order household actions by when they ask for action, not by appliance:
  // waste first, then the earliest start; postponed tasks last.
  function householdOrder(waste, appliances) {
    var due = function (a) { return a.kind === "washer-postpone" ? Infinity : toMin(a.params.startAt); };
    return waste.concat(appliances.slice().sort(function (a, b) { return due(a) - due(b); }));
  }

  // ---- real commute (habiwise.commute_briefing) ----------------------------------
  // The snapshot holds estimates, arrival times, the advice as codes and a drawing
  // in local metres. This layer re-checks the age against the clock, converts the
  // advice to display parameters and never fills a gap with simulated data.
  var SOURCE = "Routes en verkeersmeldingen";
  var hhmm = function (instant) { return instant ? instant.slice(11, 16) : null; };

  function roadsText(roads) { return roads && roads.length ? roads.join(" ") : "wegen onbekend"; }

  function liveMobility(c, now) {
    if (!c || c.provenance === "unavailable") {
      return { unavailable: true, provenance: { status: "unavailable", source: SOURCE, asOf: null, reason: c ? c.reason : "not-refreshed" } };
    }
    var ageMin = (now.getTime() - Date.parse(c.retrievedAt)) / 60000;
    if (ageMin < -2 || ageMin > c.staleMinutes) {
      return { unavailable: true, provenance: { status: "unavailable", source: SOURCE, asOf: c.retrievedAt, reason: ageMin < 0 ? "clock" : "expired" } };
    }
    var stale = ageMin > c.freshMinutes;
    var j = c.journey;
    var reference = j.typicalMinutes !== null ? j.typicalMinutes : j.freeFlowMinutes;
    var delay = reference === null ? null : j.minutes - reference;
    var calculatedAt = hhmm(c.retrievedAt);
    var a = c.advice;
    var lateBy = a.lateBySeconds === null ? null : Math.round(a.lateBySeconds / 60);
    var latestArrival = hhmm(a.latestArrival);
    // "Leaving now" means now, not when the estimate was retrieved: the arrival is the
    // clock plus the journey. A later departure keeps its own scheduled arrival.
    var nowMin = toMin(localParts(now).time);
    var arrivesNow = function (minutes) { return fromMin((nowMin + minutes) % DAY); };
    var common = { minutes: j.minutes, arriveAt: arrivesNow(j.minutes), delayMinutes: delay, cause: a.cause, lateByMinutes: lateBy, latestArrival: latestArrival };

    var alternatives = c.alternatives.map(function (alt, i) {
      return { id: "alt" + i, name: "Alternatief via " + roadsText(alt.roads), minutes: alt.minutes, deltaMinutes: alt.minutes - j.minutes,
        arriveAt: arrivesNow(alt.minutes), sooner: alt.sooner, roads: alt.roads, km: alt.km };
    });
    var later = c.later.map(function (d) {
      return d.available
        ? { minutesAhead: d.minutesAhead, departAt: hhmm(d.departure), minutes: d.minutes, arriveAt: hhmm(d.arrival), sooner: d.sooner, sameRoads: d.sameRoads, available: true }
        : { minutesAhead: d.minutesAhead, available: false };
    });

    var advice;
    var chosen = a.option;
    if (stale) {
      advice = { kind: "commute-stale", tone: "info", params: { minutes: j.minutes, departAt: hhmm(j.departure), calculatedAt: calculatedAt } };
    } else if (a.action === "take_alternative" && chosen && chosen.kind === "alternative") {
      var alt = alternatives[chosen.index];
      advice = { kind: "commute-alternative", tone: "caution", params: Object.assign({}, common, { route: roadsText(alt.roads), minutes: alt.minutes, arriveAt: alt.arriveAt, soonerMinutes: alt.sooner, baseArriveAt: arrivesNow(j.minutes) }) };
    } else if (a.action === "leave_later" && chosen && chosen.kind === "later") {
      var d = later.filter(function (x) { return x.minutesAhead === chosen.minutesAhead; })[0];
      advice = { kind: "commute-later", tone: "caution", params: Object.assign({}, common, { departAt: d.departAt, minutes: d.minutes, arriveAt: d.arriveAt, soonerMinutes: d.sooner, savedMinutes: j.minutes - d.minutes, sameRoads: d.sameRoads }) };
    } else if (a.action === "expect_delays") {
      advice = { kind: "commute-delays", tone: "alert", params: common };
    } else {
      advice = { kind: "commute-leave-now", tone: "good", params: common };
    }
    advice.id = "departure";
    advice.symbol = advice.kind === "commute-later" ? "home-office" : "car";
    advice.certainty = "expected";

    // Only situations that can slow traffic are relevant; a speed limit alone is not.
    var relevant = (c.events.confirmed || []).filter(function (e) {
      return e.kinds.some(function (k) { return k !== "speed_limit"; });
    });
    var reported = relevant.map(function (e) {
      return { kind: "reported", certainty: "reported", kinds: e.kinds, queueM: e.queueM, delayed: a.cause.status !== "none",
        road: null, location: "" };
    });
    return {
      provenance: { status: stale ? "stale" : "real", source: "HERE Routing, NDW", sourceLabel: "Berekend om " + calculatedAt, asOf: c.retrievedAt },
      live: true,
      yourRoute: c.preferred,
      journey: { minutes: j.minutes, normalMinutes: reference, typicalKnown: j.typicalMinutes !== null, delayMinutes: delay, arriveIfLeavingNow: arrivesNow(j.minutes), departAt: hhmm(j.departure), roads: j.roads, km: j.km },
      alternatives: alternatives,
      later: later,
      advice: advice,
      events: reported,
      eventsInfo: { state: c.events.state, unconfirmed: c.events.unconfirmed || 0, opposite: c.events.oppositeDirection || 0 },
      cause: a.cause,
      road: null,
      map: c.map ? { fictional: false, routes: c.map.routes, base: c.map.base || null, markers: c.map.situations.map(function (x) { return { kind: "reported", at: x.at }; }) } : null,
    };
  }

  // The demonstration household runs on a fixed scenario clock and fictional hourly
  // prices for the scenario day only; later hours stay unknown.
  function demoHousehold(s, asOf, nowMin, waste, dish, washer) {
    var offset = s.utcOffset;
    var offsetMin = (offset.charAt(0) === "-" ? -1 : 1) * (Number(offset.slice(1, 3)) * 60 + Number(offset.slice(4, 6)));
    var midnight = Date.parse(s.date + "T00:00:00" + offset);
    var advice = householdOrder(waste, [dish, washer].filter(Boolean)).map(function (a) {
      if (!a.params.startAt || !a.params.finishAt || a.kind === "washer-postpone") return a;
      var start = toMin(a.params.startAt);
      var end = toMin(a.params.finishAt);
      if (end <= start) end += DAY;
      return Object.assign({}, a, { chartWindow: { startMs: midnight + start * 60000, endMs: midnight + end * 60000 } });
    });
    var slots = s.energy.today.map(function (price, hour) {
      return { startMs: midnight + hour * 3600000, endMs: midnight + (hour + 1) * 3600000, price: price };
    });
    return {
      provenance: simulated("Gesimuleerde dynamische tarieven", asOf),
      tariffs: { currency: "EUR", unit: "kWh", tomorrow: { status: s.energy.tomorrow.status, publishedAround: "13:00", driver: s.energy.tomorrow.driver } },
      chart: priceChart(slots, midnight + nowMin * 60000, { offsetMin: offsetMin }),
      advice: advice,
      nowMin: nowMin,
    };
  }

  // ---- headline ---------------------------------------------------------------
  function headline(s, parts) {
    var m = parts.mobility;
    if (m && m.journey.delayMinutes >= 20) return { kind: "traffic", params: { road: m.events[0] ? m.events[0].road : null, advice: m.advice.kind } };
    if (parts.frost) return { kind: "frost", params: { minC: s.weather.minC } };
    if (s.weather.condition === "heavy-rain" || s.weather.condition === "rain") {
      var dry = parts.outdoor.filter(function (a) { return a.kind === "dry-from"; })[0];
      return { kind: "rain", params: { dryFrom: dry ? dry.params.at : null } };
    }
    if (parts.waste.length) return { kind: "waste", params: { label: parts.waste[0].params.label } };
    if (s.dayType === "weekend") return { kind: "weekend", params: { condition: s.weather.condition } };
    if (s.workLocation === "home") return { kind: "home", params: { condition: s.weather.condition } };
    return { kind: "calm", params: { condition: s.weather.condition, maxC: s.weather.maxC } };
  }

  // ---- solar ----------------------------------------------------------------
  function solarBlock(s, live, today) {
    if (!live) {
      var base = { sunrise: s.solar.sunrise, sunset: s.solar.sunset, daylightSeconds: s.solar.daylightSeconds, daylightChangeSeconds: s.solar.daylightChangeSeconds };
      return Object.assign({ provenance: simulated("habiwise.solar_geometry, generieke locatie", null) }, base);
    }
    var ls = live.solar || { provenance: "unavailable", reason: "missing-snapshot" };
    if (ls.provenance !== "real") {
      return { provenance: { status: "unavailable", source: "habiwise.solar_geometry", asOf: live.generatedAt || null, reason: ls.reason } };
    }
    var hhmm = function (instant) { return instant ? instant.slice(11, 16) : null; };
    return {
      provenance: {
        status: ls.date === today ? "real" : "stale",
        source: "habiwise.solar_geometry",
        asOf: live.generatedAt,
        forDate: ls.date,
      },
      sunrise: hhmm(ls.sunrise),
      sunset: hhmm(ls.sunset),
      daylightSeconds: ls.daylightSeconds,
      daylightChangeSeconds: ls.daylightChangeSeconds,
    };
  }

  // ---- public entry point ---------------------------------------------------
  /**
   * build(scenario, options) -> briefing
   * options.live: the local snapshot (window.HABIWISE_LIVE) or null.
   * options.today: local date (YYYY-MM-DD) used to judge snapshot freshness.
   */
  function build(s, options) {
    options = options || {};
    var nowMin = toMin(s.time);
    var asOf = iso(s.date, s.time, s.utcOffset);
    var frost = frostAdvice(s);
    var rain = rainAdvice(s);
    var clothing = clothingAdvice(s);
    var waste = wasteAdvice(s, nowMin);
    var outdoor = outdoorAdvice(s);
    var mob = mobility(s, nowMin, frost, asOf);
    var dish = dishwasherAdvice(s, nowMin);
    var washer = washerAdvice(s, nowMin, dish.window);
    var parts = { mobility: mob, frost: frost, outdoor: outdoor, waste: waste };

    // Morning advice: every relevant item, most actionable first. Urgent or
    // time-critical items are pinned; a client may rotate the others.
    var rank = { alert: 0, caution: 1, info: 2, good: 3 };
    var morningAdvice = [frost].concat(waste, [mob ? mob.advice : null, rain, clothing], outdoor, [dish, washer])
      .filter(Boolean)
      .map(function (a, i) { return { advice: a, i: i }; })
      .sort(function (a, b) { return rank[a.advice.tone] - rank[b.advice.tone] || a.i - b.i; })
      .map(function (x) {
        return Object.assign({}, x.advice, { pinned: x.advice.tone === "alert" || x.advice.kind === "waste-out" });
      });

    var hourly = upcoming(s.weather.hourly, nowMin, 12);
    var rainy = s.weather.nowcast.some(function (x) { return x > 0; });
    var sections = [
      { id: "national", futureSource: "NOS", items: s.news.national },
      { id: "regional", futureSource: "Noordhollands Dagblad", area: "Schagen en omgeving", items: s.news.regional },
      { id: "local", futureSource: "Lokale bronnen", items: s.news.local },
    ].filter(function (x) { return x.items && x.items.length; });

    var briefing = {
      schema: SCHEMA,
      version: VERSION,
      generatedAt: asOf,
      locale: "nl-NL",
      timezone: "Europe/Amsterdam",
      context: {
        scenarioId: s.id,
        mode: options.live ? "live" : "demo",
        date: s.date,
        localTime: s.time,
        now: asOf,
        dayType: s.dayType,
        workLocation: s.workLocation,
      },
      morning: {
        headline: headline(s, parts),
        atmosphere: atmosphere(s, nowMin),
        advice: morningAdvice,
      },
      weather: {
        provenance: simulated("Gesimuleerde weersverwachting", asOf),
        current: {
          condition: s.weather.condition,
          temperatureC: s.weather.temperatureC,
          feelsLikeC: s.weather.feelsLikeC,
          windBft: s.weather.windBft,
          windDirection: s.weather.windDirection,
          humidityPercent: s.weather.humidity,
          minC: s.weather.minC,
          maxC: s.weather.maxC,
        },
        developments: s.weather.developments,
        hourly: hourly,
        nowcast: {
          provenance: simulated("Gesimuleerde neerslagverwachting", asOf), intervalMinutes: 5, startsAt: s.time, intensityMmPerHour: s.weather.nowcast, anyPrecipitation: rainy,
          // Same shape as real data: one step per five minutes, all predictions.
          steps: s.weather.nowcast.map(function (mm, i) { return { validAtMs: Date.parse(asOf) + (i + 1) * 300000, kind: "forecast", mmPerHour: mm }; }),
          advice: null,
        },
        advice: outdoor.concat(rain ? [rain] : []),
        solar: solarBlock(s, options.live, options.today),
        radar: { provenance: { status: "unavailable", source: "KNMI-radar", asOf: null, reason: "demo" } },
      },
      mobility: mob,
      household: demoHousehold(s, asOf, nowMin, waste, dish, washer),
      news: sections.length ? {
        provenance: simulated("Fictieve voorbeeldberichten", asOf),
        fictional: true,
        sections: sections,
      } : null,
      audio: Object.assign({ provenance: simulated("Concept, geen afspeelapparaat", null), concept: true }, s.audio),
    };
    // Scenes appear only when they hold something useful.
    briefing.scenes = ["morning", "weather", "mobility", "household", "news"].filter(function (id) {
      return briefing[id] !== null && briefing[id] !== undefined;
    });
    return briefing;
  }

  // ---- rolling price window ---------------------------------------------------------
  // The electricity chart shows the next 24 hours from the current quarter-hour,
  // not midnight to midnight. Slots are absolute instants, so midnight and
  // daylight-saving changes need no special cases. Intervals without a published
  // price are simply absent; nothing is estimated.
  var QUARTER = 15 * 60000;
  var WINDOW = 24 * 3600000;

  /** Local clock parts of an instant in a zone: {timeZone} or {offsetMin}. */
  function zoneParts(ms, zone) {
    if (zone.timeZone) {
      var f = new Intl.DateTimeFormat("en-CA", { timeZone: zone.timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(ms));
      var get = function (t) { return Number(f.filter(function (x) { return x.type === t; })[0].value); };
      return { date: get("year") * 10000 + get("month") * 100 + get("day"), h: get("hour"), m: get("minute") };
    }
    var d = new Date(ms + zone.offsetMin * 60000);
    return { date: d.getUTCFullYear() * 10000 + (d.getUTCMonth() + 1) * 100 + d.getUTCDate(), h: d.getUTCHours(), m: d.getUTCMinutes() };
  }

  function priceChart(slots, nowMs, zone) {
    var startMs = Math.floor(nowMs / QUARTER) * QUARTER;
    var endMs = startMs + WINDOW;
    var visible = slots.filter(function (x) { return x.endMs > startMs && x.startMs < endMs && isFinite(x.price); })
      .sort(function (a, b) { return a.startMs - b.startMs; });
    var prices = visible.map(function (x) { return x.price; });
    return {
      startMs: startMs, endMs: endMs, nowMs: nowMs, zone: zone, slots: visible,
      minPrice: prices.length ? Math.min.apply(null, prices) : null,
      maxPrice: prices.length ? Math.max.apply(null, prices) : null,
      knownUntilMs: visible.length ? visible[visible.length - 1].endMs : null,
    };
  }

  // ---- actual household data ---------------------------------------------------
  // The live snapshot (habiwise.morning-studio.live) already holds presentation-
  // neutral weather, prices and advice computed by Habiwise. This layer only
  // re-checks freshness against the clock, converts instants to local times and
  // adds display symbols. It never fills a gap with simulated data.
  var SYMBOL = {
    clothing: "jacket", umbrella: "umbrella", raincoat: "raincoat", frost: "frost",
    "dishwasher-delay": "dishwasher", "dishwasher-anytime": "dishwasher", "dishwasher-solar": "dishwasher",
    "washer-today": "washer", "washer-postpone": "washer", "washer-solar": "washer",
    "dishwasher-planned": "dishwasher", "washer-planned": "washer",
    "dryer-today": "dryer", "robot-vacuum-today": "robot-vacuum",
  };
  var TIMES = ["from", "until", "at", "startAt", "finishAt", "tomorrowStartAt", "tomorrowFinishAt"];
  var COMPASS = ["N", "NO", "O", "ZO", "Z", "ZW", "W", "NW"];

  function hhmm(instant) { return instant ? instant.slice(11, 16) : null; }
  function compass(degrees) {
    return degrees === null || degrees === undefined ? null : COMPASS[Math.round(degrees / 45) % 8];
  }
  function localParts(now) {
    var f = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Europe/Amsterdam", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "longOffset",
    }).formatToParts(now);
    var get = function (type) { return f.filter(function (x) { return x.type === type; })[0].value; };
    var offset = get("timeZoneName").replace("GMT", "") || "+00:00";
    return { date: get("year") + "-" + get("month") + "-" + get("day"), time: get("hour") + ":" + get("minute"), offset: offset };
  }

  function liveAdvice(a, windDirection) {
    var params = Object.assign({}, a.params);
    TIMES.forEach(function (key) { if (typeof params[key] === "string") params[key] = hhmm(params[key]); });
    // A run that starts after midnight says so; one that only ends tomorrow marks its end.
    if (a.params.startDay === "tomorrow" && params.startAt) params.startAt += " (morgen)";
    else if (a.params.finishDay === "tomorrow" && params.finishAt) params.finishAt += " (morgen)";
    if (a.kind === "clothing") params.windDirection = windDirection;
    if (a.kind === "frost") params.scrapeMinutes = null;
    return Object.assign({}, a, { symbol: SYMBOL[a.kind] || "info", params: params });
  }

  // Advice disappears once its moment has passed; nothing replaces it. An
  // appliance start is only advice until that start: Habiwise cannot know
  // whether it was followed, so it never assumes the appliance is running.
  function adviceDeadline(a) {
    var p = a.params;
    if (a.kind === "washer-postpone") return p.tomorrowStartAt;
    if (p.startAt) return p.startAt;
    return p.until || p.at || null;
  }
  function stillRelevant(a, now) {
    var end = adviceDeadline(a);
    return !end || new Date(end) > now;
  }

  // Tomorrow's prices are reported unpublished only until they are expected;
  // after that, a snapshot that lacks them cannot tell.
  function tomorrowStatus(tomorrow, now) {
    if (tomorrow.status === "not-published" && tomorrow.expectedFrom && now >= new Date(tomorrow.expectedFrom)) return "unknown";
    return tomorrow.status;
  }

  function unavailable(source, reason, asOf) {
    return { status: "unavailable", source: source, asOf: asOf || null, reason: reason || "missing-snapshot" };
  }

  // The precipitation block is its own source (KNMI radar), independent of the
  // forecast: it is real, stale or unavailable on its own.
  function livePrecipitation(lp, now) {
    var none = function (reason, asOf) {
      return {
        nowcast: { provenance: unavailable("KNMI-radar", reason, asOf), intervalMinutes: 5, startsAt: null, steps: [], advice: null },
        radar: { provenance: unavailable("KNMI-radar", reason, asOf) },
      };
    };
    if (!lp) return none("missing-snapshot");
    if (lp.provenance === "unavailable") return none(lp.reason, lp.retrievedAt);
    if (now >= new Date(lp.validUntil)) return none("expired", lp.retrievedAt);
    var status = lp.provenance;
    if (status === "real" && now > new Date(lp.freshUntil)) status = "stale";
    var provenance = {
      status: status,
      source: lp.source.provider + " · " + lp.source.dataset,
      sourceLabel: "KNMI-radar",
      asOf: lp.analysisAt,
      attribution: lp.source.attribution,
      licence: lp.source.licence,
    };
    var steps = lp.series.map(function (x) {
      return { validAtMs: Date.parse(x.validAt), kind: x.kind, mmPerHour: x.intensityMmPerHour };
    });
    var advice = status === "real" && lp.advice && now < new Date(lp.advice.validUntil) ? lp.advice : null;
    return {
      nowcast: { provenance: provenance, intervalMinutes: lp.intervalMinutes, startsAt: null, steps: steps, advice: advice, adviceStale: status === "real" && !advice },
      radar: {
        provenance: provenance,
        radiusKm: lp.coverage.radiusKm,
        size: lp.radar.size,
        levels: lp.radar.levelsMmPerHour,
        frames: lp.radar.frames.map(function (f) { return { validAtMs: Date.parse(f.validAt), kind: f.kind, rows: f.rows }; }),
        map: lp.radar.map,
        analysisAtMs: Date.parse(lp.analysisAt),
      },
    };
  }

  function liveWeather(lw, now, solar, precipitation) {
    var nowcast = precipitation.nowcast;
    var radar = precipitation.radar;
    var empty = function (provenance) {
      return { provenance: provenance, current: null, developments: [], hourly: [], nowcast: nowcast, advice: [], solar: solar, radar: radar };
    };
    if (!lw || !lw.current) return empty(unavailable("Open-Meteo", lw ? lw.reason : "missing-snapshot", lw && lw.retrievedAt));
    var future = lw.hourly.filter(function (h) { return new Date(h.validAt) > now; });
    if (!future.length) return empty(unavailable("Open-Meteo", "expired", lw.retrievedAt));
    var status = lw.provenance;
    if (status === "real" && lw.freshUntil && now > new Date(lw.freshUntil)) status = "stale";
    var c = lw.current;
    var direction = compass(c.windDirectionDegrees);
    var temps = future.slice(0, 12).map(function (h) { return h.temperatureC; }).filter(function (t) { return t !== null; });
    var advice = status === "stale" ? [] : lw.advice
      .filter(function (a) { return stillRelevant(a, now); })
      .map(function (a) { return liveAdvice(a, direction); });
    return {
      provenance: {
        status: status,
        source: status === "simulated" ? "Gesimuleerde weersverwachting (Habiwise)" : lw.source.provider + " · " + lw.source.model,
        sourceLabel: status === "simulated" ? null : "Open-Meteo",
        asOf: lw.retrievedAt,
        attribution: lw.source.attribution || null,
      },
      current: {
        condition: c.condition || null,
        temperatureC: c.temperatureC,
        feelsLikeC: c.apparentTemperatureC,
        windBft: c.windBeaufort,
        windDirection: direction,
        humidityPercent: c.relativeHumidityPercent,
        minC: temps.length ? Math.min.apply(null, temps) : null,
        maxC: temps.length ? Math.max.apply(null, temps) : null,
        validAt: c.validAt,
      },
      developments: [],
      hourly: future.slice(0, 24).map(function (h) {
        return {
          hour: Number(h.validAt.slice(11, 13)),
          validAt: h.validAt,
          temperatureC: h.temperatureC,
          feelsLikeC: h.apparentTemperatureC,
          condition: h.condition || null,
          precipitationMm: h.precipitationMm,
          precipitationProbability: null,
        };
      }),
      nowcast: nowcast,
      advice: advice,
      solar: solar,
      radar: radar,
    };
  }

  function minutesOf(instant) { return toMin(hhmm(instant)); }

  function liveHousehold(lh, now, nowMin, today, timeZone) {
    var empty = function (provenance) {
      return { provenance: provenance, tariffs: null, chart: null, advice: [], nowMin: nowMin };
    };
    if (!lh || !lh.tariffs) return empty(unavailable("Zonneplan", lh ? lh.reason : "missing-snapshot", lh && lh.fetchedAt));
    // Prices cover the moment they are shown for, not a calendar day: a snapshot
    // written yesterday evening with tomorrow's prices stays valid after midnight.
    if (now >= new Date(lh.validUntil)) {
      return empty(unavailable("Zonneplan", "no-current-prices", lh.fetchedAt));
    }
    var tomorrow = tomorrowStatus(lh.tariffs.tomorrow, now);
    var slots = lh.tariffs.today.intervals.concat(lh.tariffs.tomorrow.intervals || []).map(function (i) {
      return { startMs: Date.parse(i.start), endMs: Date.parse(i.end), price: i.price };
    });
    return {
      provenance: { status: lh.provenance, source: "Zonneplan · dynamische stroomtarieven", sourceLabel: "Zonneplan", asOf: lh.fetchedAt },
      tariffs: {
        currency: lh.currency,
        unit: lh.unit,
        taxIncluded: lh.taxIncluded,
        tomorrow: { status: tomorrow, publishedAround: "13:00" },
      },
      chart: priceChart(slots, now.getTime(), { timeZone: timeZone }),
      advice: lh.advice.filter(function (a) { return stillRelevant(a, now); }).map(function (a) {
        var mapped = liveAdvice(a, null);
        if (a.kind === "washer-today") mapped.params.tomorrowStatus = tomorrow;
        // Absolute run window, for highlighting on the rolling chart. A postponed
        // wash starts tomorrow and is not highlighted.
        if (a.params.startAt && a.params.finishAt && a.kind !== "washer-postpone") {
          mapped.chartWindow = { startMs: Date.parse(a.params.startAt), endMs: Date.parse(a.params.finishAt) };
        }
        return mapped;
      }),
      nowMin: nowMin,
    };
  }

  // ---- real waste calendar (habiwise.waste_briefing) -----------------------------------
  // The snapshot lists the upcoming collection days and, for each, the windows in
  // which a bin card belongs (computed from the household's routines). This layer
  // only compares the clock with those windows and with the label's validity; it
  // never invents a date and never keeps showing a day that has passed.
  var DAY_MS = 86400000;
  function dayNumber(date) { return Date.UTC(Number(date.slice(0, 4)), Number(date.slice(5, 7)) - 1, Number(date.slice(8, 10))) / DAY_MS; }

  // ---- network health (habiwise.network_briefing) ------------------------------------
  // The snapshot says only whether a lasting problem exists or one was just solved;
  // a healthy, unknown or old reading yields null and Thuis shows nothing.
  function liveNetwork(ln, timeZone) {
    if (!ln || ln.provenance !== "real" || !ln.card) return null;
    var c = ln.card;
    var at = function (iso) {
      return new Intl.DateTimeFormat("nl-NL", { timeZone: timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(iso));
    };
    return {
      kind: c.kind, key: c.key, severity: c.severity || null, since: at(c.since), more: c.more || 0,
      latencyMs: c.latencyMs == null ? null : Math.round(c.latencyMs),
      failurePct: c.failureRatio == null ? null : Math.round(c.failureRatio * 100),
    };
  }

  /** null when no calendar is configured: Thuis then says nothing about waste. */
  function liveWaste(lw, now, today) {
    if (!lw || (lw.provenance === "unavailable" && lw.reason === "not-configured")) return null;
    var ms = now.getTime();
    var source = function (status, reason) {
      return { status: status, source: "HVC · afvalkalender", sourceLabel: "HVC afvalkalender", asOf: (lw.retrievedAt) || null, reason: reason || null };
    };
    // Only a calendar that cannot be relied on needs attention; one that is merely not fetched yet stays quiet.
    var none = function (reason) { return { provenance: source("unavailable", reason), days: [], cards: [], current: null, attention: reason === "not-refreshed" ? null : reason, endsSoon: false, ageDays: null, coveredUntil: null }; };
    if (lw.provenance === "unavailable") return none(lw.reason);
    if (ms >= Date.parse(lw.validUntil)) return none("expired");
    var status = ms < Date.parse(lw.freshUntil) ? "real" : "stale";
    var ageDays = Math.floor((ms - Date.parse(lw.retrievedAt)) / DAY_MS);
    var days = lw.days.filter(function (d) {
      return ms < Date.parse(d.windows[d.windows.length - 1].until);
    }).map(function (d) {
      var active = d.windows.filter(function (w) { return Date.parse(w.from) <= ms && ms < Date.parse(w.until); })[0];
      return {
        date: d.date,
        diff: dayNumber(d.date) - dayNumber(today),
        names: d.items.map(function (i) { return i.name; }),
        kinds: d.items.map(function (i) { return i.kind; }),
        out: active ? (active.when === "evening-before" ? "tonight" : "this-morning") : null,
      };
    });
    var cards = days.filter(function (d) { return d.out; }).map(function (d) {
      return {
        id: "waste-" + d.date, kind: "waste-out", tone: "caution", symbol: "waste-" + d.kinds[0],
        certainty: status === "real" ? "known" : "expected", pinned: true,
        params: { when: d.out, names: d.names, kinds: d.kinds, date: d.date, staleDays: status === "stale" ? ageDays : null },
        reason: { kind: "waste-calendar", params: {} },
      };
    });
    var over = dayNumber(lw.coveredUntil) < dayNumber(today);
    return {
      provenance: source(status),
      days: days,
      cards: cards,
      // The day whose bin card is due now (tonight or this morning); Thuis shows only that one.
      current: days.filter(function (d) { return d.out; })[0] || null,
      // A calendar that cannot be relied on is flagged quietly, so a missed collection never goes unnoticed.
      attention: over ? "schedule-ended" : null,
      ageDays: ageDays,
      coveredUntil: lw.coveredUntil,
      // The calendar HVC has published ends soon (typically at New Year): later days are unknown, not empty.
      endsSoon: dayNumber(lw.coveredUntil) - dayNumber(today) < 21,
    };
  }

  // ---- real news --------------------------------------------------------------
  // Each source is labelled from its own retrieval time, so one slow feed does
  // not hide the others. Expired sources and their articles are dropped.
  function newsSourceStatus(src, n, now) {
    if (!src.retrievedAt) return "unavailable";
    var age = (now.getTime() - Date.parse(src.retrievedAt)) / 60000;
    if (age < -2 || age > n.staleMinutes) return "unavailable";
    return age > n.freshMinutes ? "stale" : "real";
  }

  function liveNews(n, now) {
    var unavailable = function (reason, sources) {
      return { live: true, provenance: { status: "unavailable", source: "RSS", asOf: null, reason: reason }, sources: sources || [], stories: [] };
    };
    if (!n || n.provenance === "unavailable" && !n.sources) return unavailable(n ? n.reason : "not-refreshed");
    var sources = (n.sources || []).map(function (src) {
      return Object.assign({}, src, { provenance: newsSourceStatus(src, n, now) });
    });
    var status = {};
    sources.forEach(function (src) { status[src.id] = src; });
    var stories = (n.articles || []).filter(function (a) {
      return status[a.source] && status[a.source].provenance !== "unavailable";
    }).map(function (a) {
      var src = status[a.source];
      var published = a.publishedAt ? Date.parse(a.publishedAt) : NaN;
      return {
        id: a.id, title: a.headline, url: a.url, introduction: a.introduction || null,
        // Photographs are local files next to the snapshot (the page renders offline).
        photo: a.photo ? "data/" + a.photo : null, photoCredit: a.photo ? a.photoCredit || null : null,
        source: { id: src.id, name: src.name, logo: src.logo || null }, scope: src.scope,
        minutesAgo: isNaN(published) ? null : Math.max(0, Math.round((now.getTime() - published) / 60000)),
        provenance: src.provenance,
      };
    });
    if (!stories.length) {
      return unavailable(sources.some(function (src) { return src.provenance !== "unavailable"; }) ? "no-recent-articles" : (n.reason || "sources-unavailable"), sources);
    }
    var usable = sources.filter(function (src) { return src.provenance !== "unavailable"; });
    var anyReal = usable.some(function (src) { return src.provenance === "real"; });
    return {
      live: true,
      provenance: {
        status: anyReal ? "real" : "stale", source: "RSS", asOf: null,
        // A stale label stays plain: publisher names are not lower-cased into it.
        sourceLabel: anyReal ? usable.map(function (src) { return src.name; }).join(" · ") : null,
      },
      missing: sources.filter(function (src) { return src.provenance === "unavailable"; }).map(function (src) { return src.name; }),
      sources: sources,
      stories: stories,
    };
  }

  function liveSolar(live, today) {
    // Reuse the regular solar block; it never falls back to simulated times.
    return solarBlock(null, live, today);
  }

  // ---- day context ------------------------------------------------------------
  // Python lists the parts of the day and the commute window for the local day
  // (`context` in the snapshot); this only selects the part that contains `now`.
  // Without a usable context (an older snapshot, one from yesterday, a
  // demonstration) the same default boundaries are applied to the clock, and
  // nothing about the commute is hidden.
  var DEFAULT_PARTS = [["night", 0], ["morning", 300], ["midday", 720], ["dinner", 1020], ["evening", 1200]];

  function dayContext(ctx, now, nowMin) {
    var ms = now.getTime();
    if (ctx && ctx.validUntil && ms < Date.parse(ctx.validUntil) && ctx.phases && ctx.phases.length) {
      var part = ctx.phases.filter(function (p) { return Date.parse(p.from) <= ms && ms < Date.parse(p.until); })[0];
      if (part) {
        return {
          known: true,
          part: part.id,
          date: ctx.date,
          dayType: ctx.dayType,
          freeBecause: ctx.freeBecause || null,
          weekday: ctx.weekday || null,
          commuteRelevant: !!(ctx.commute && ctx.commute.window && Date.parse(ctx.commute.window.relevantFrom) <= ms && ms < Date.parse(ctx.commute.window.relevantUntil)),
          tomorrow: ctx.tomorrow || null,
        };
      }
    }
    var id = DEFAULT_PARTS.filter(function (p) { return nowMin >= p[1]; }).pop()[0];
    return { known: false, part: id, date: null, dayType: null, freeBecause: null, weekday: null, commuteRelevant: true, tomorrow: null };
  }

  /** Tomorrow's outlook from the stored hourly forecast, or null when it is not covered. */
  function tomorrowOutlook(hourly, tomorrow) {
    if (!tomorrow || !hourly) return null;
    var hours = hourly.filter(function (h) { return h.validAt.slice(0, 10) === tomorrow.date; });
    // Daytime has to be covered; a forecast that ends at breakfast says nothing about tomorrow.
    var daytime = hours.filter(function (h) { var hr = Number(h.validAt.slice(11, 13)); return hr >= 7 && hr <= 22; });
    if (daytime.length < 12) return null;
    var temps = daytime.map(function (h) { return h.temperatureC; }).filter(function (t) { return t !== null; });
    if (!temps.length) return null;
    var wet = daytime.filter(function (h) { return h.precipitationMm >= 0.2; });
    var mid = daytime.filter(function (h) { return h.validAt.slice(11, 13) === "13"; })[0] || daytime[0];
    return {
      minC: Math.min.apply(null, temps), maxC: Math.max.apply(null, temps),
      rain: wet.length >= 2, rainFrom: wet.length >= 2 ? wet[0].validAt.slice(11, 16) : null,
      condition: mid.condition || null,
    };
  }

  // ---- what matters now ---------------------------------------------------------
  // The first scene shows at most three cards, chosen for the part of the day by
  // the policy Python publishes in `context.cards` (day_context.py). Without a
  // policy (an older snapshot) nothing is filtered.
  function cardGroup(a, policy) {
    var groups = policy.groups;
    for (var g in groups) {
      if (groups[g].some(function (prefix) { return a.kind.indexOf(prefix) === 0; })) return g;
    }
    return a.tone === "alert" ? "weather-alert" : "weather";
  }

  function selectCards(part, advice, policy) {
    if (!policy) return advice;
    var allowed = policy.phases[part] || policy.phases.morning;
    return advice.filter(function (a) { return allowed.indexOf(cardGroup(a, policy)) >= 0; }).slice(0, policy.max);
  }

  /**
   * buildLive(base, live, options) -> briefing for the actual household.
   * base: a scenario used only for the parts without a real source (mobility,
   * news, audio), which keep their simulated or fictional labels.
   * options.now: a Date; options.today: local date (YYYY-MM-DD).
   */
  function buildLive(base, live, options) {
    var now = options.now || new Date();
    var local = localParts(now);
    var nowMin = toMin(local.time);
    var asOf = iso(local.date, local.time, local.offset);
    var demo = build(base, {});
    var solar = liveSolar(live, options.today || local.date);
    var weather = liveWeather(live.weather, now, solar, livePrecipitation(live.precipitation, now));
    var zone = { timeZone: live.timezone || "Europe/Amsterdam" };
    var household = liveHousehold(live.household, now, nowMin, options.today || local.date, zone.timeZone);
    // Modelled solar production (null without a configured installation: the
    // screens then show nothing). Real or stale, it never comes from simulated data.
    var production = H.solar.view(live.solarProduction, now.getTime(), zone);
    weather.production = production;
    household.production = production;
    var frost = weather.advice.filter(function (a) { return a.kind === "frost"; })[0];
    var rain = weather.advice.filter(function (a) { return a.kind === "umbrella" || a.kind === "raincoat"; })[0];
    var c = weather.current;

    var headlineValue;
    var service = live.service || null;
    if (!c) headlineValue = { kind: "weather-unavailable", params: { state: service ? service.weather : null } };
    else if (weather.provenance.status === "stale") headlineValue = { kind: "weather-stale", params: { served: !!service, offline: !!(live.network && live.network.provenance === "real" && live.network.card && live.network.card.kind === "problem" && live.network.card.key === "internet-unreachable") } };
    else if (frost) headlineValue = { kind: "frost", params: { minC: frost.params.minC } };
    else if (rain || c.condition === "rain" || c.condition === "heavy-rain") headlineValue = { kind: "rain", params: { dryFrom: null } };
    else headlineValue = { kind: "calm", params: { condition: c.condition, maxC: c.maxC } };
    var day = dayContext(live.context, now, nowMin);
    // From dinner on the day's high lies behind us; the current temperature says more.
    // "Later tot X" is only true while it still gets noticeably warmer.
    if (c && headlineValue.kind === "calm") {
      headlineValue.params.nowC = c.temperatureC;
      headlineValue.params.later = (day.part === "morning" || day.part === "midday") && c.maxC - c.temperatureC >= 2;
    }
    // A free day is said once the weather has nothing urgent to add; in the
    // evening the next day takes over the headline.
    if (c && headlineValue.kind === "calm" && day.known && day.dayType === "free" && (day.part === "morning" || day.part === "midday")) {
      headlineValue = { kind: "free-day", params: { nowC: c.temperatureC, later: c.maxC - c.temperatureC >= 2, reason: day.freeBecause || (day.weekday === "sat" || day.weekday === "sun" ? null : "day-off"), condition: c.condition, maxC: c.maxC } };
    }
    // "Neem de tijd" belongs to the morning rush; later in the day frost is a plain warning.
    if (headlineValue.kind === "frost" && day.part !== "morning") headlineValue.params.later = true;
    if (c && headlineValue.kind !== "weather-stale" && day.known && day.part === "evening" && day.tomorrow) {
      var outlook = tomorrowOutlook(live.weather && live.weather.hourly, day.tomorrow);
      headlineValue = { kind: "tomorrow", params: Object.assign({
        known: !!outlook,
        // An ordinary weekend says nothing new; a holiday, a day off or a free weekday does.
        free: day.tomorrow.dayType === "free" && (!!day.tomorrow.freeBecause || ["sat", "sun"].indexOf(day.tomorrow.weekday) < 0), reason: day.tomorrow.freeBecause, weekday: day.tomorrow.weekday,
      }, outlook || {}) };
    }

    // The sky follows the sun: dark before dawn and after dusk, warm around both.
    var sunUp = solar.provenance.status === "unavailable";
    var rise = sunUp ? null : toMin(solar.sunrise);
    var set = sunUp ? null : toMin(solar.sunset);
    var phase, skyPhase;
    if (rise === null) {
      phase = nowMin < 7 * 60 ? "night" : nowMin < 9 * 60 ? "dawn" : nowMin < 17 * 60 ? "day" : nowMin < 18 * 60 + 30 ? "dusk" : "night";
    } else {
      phase = nowMin < rise - 40 ? "night" : nowMin < rise + 50 ? "dawn" : nowMin < set - 40 ? "day" : nowMin < set + 40 ? "dusk" : "night";
    }
    skyPhase = phase === "dusk" ? "dawn" : phase; // dusk shares the warm horizon of dawn
    var cond = c ? c.condition : null;
    var sky = cond === "rain" || cond === "heavy-rain" ? "rain"
      : cond === "clear" && c.temperatureC <= 0 ? "frost" : cond === "clear" ? "clear" : "cloudy";

    // Only advice from actual data reaches the morning cards. Simulated
    // mobility keeps its own scene and label.
    var rank = { alert: 0, caution: 1, info: 2, good: 3 };
    // A configured commute is real or unavailable, never simulated. Without one
    // the labelled demonstration traffic stays, as before.
    var commute = live.commute || null;
    // Without a configured commute the scene is left out: the live studio never shows simulated traffic.
    var noCommute = !commute || (commute.provenance === "unavailable" && commute.reason === "not-configured");
    // Commute advice only belongs to the routine's commute window: outside it
    // (afternoon, evening, free days) it disappears instead of ageing on screen.
    var mobilityValue = !day.commuteRelevant || noCommute ? null : liveMobility(commute, now);
    // Stale travel time is not a recommendation: it joins the other cards in
    // normal order instead of leading the morning screen.
    var commuteLive = mobilityValue && mobilityValue.live ? mobilityValue : null;
    var commuteAdvice = commuteLive && commuteLive.provenance.status === "real" ? [commuteLive.advice] : [];
    var commuteStale = commuteLive && commuteLive.provenance.status === "stale" ? [commuteLive.advice] : [];
    var wasteLive = liveWaste(live.waste, now, local.date);
    household.waste = wasteLive;
    household.network = liveNetwork(live.network, zone.timeZone);
    // A bin card is time-critical (the collection is tonight or this morning), so it leads the other cautions.
    var morningAdvice = (wasteLive ? wasteLive.cards : []).concat(weather.advice, household.advice, commuteStale)
      .map(function (a, i) { return { advice: a, i: i }; })
      .sort(function (a, b) { return rank[a.advice.tone] - rank[b.advice.tone] || a.i - b.i; })
      .map(function (x) { return Object.assign({}, x.advice, { pinned: x.advice.tone === "alert" }); });
    // The departure recommendation comes first on the morning screen. It stays
    // pinned when it asks for a change of plan or warns of delays.
    morningAdvice = commuteAdvice.map(function (a) {
      return Object.assign({}, a, { pinned: a.tone === "alert" || a.tone === "caution" });
    }).concat(morningAdvice);

    morningAdvice = selectCards(day.part, morningAdvice, day.known ? live.context.cards : null);

    var briefing = Object.assign({}, demo, {
      generatedAt: asOf,
      service: service,
      context: Object.assign({}, demo.context, {
        scenarioId: "today",
        mode: "live",
        date: local.date,
        localTime: local.time,
        now: asOf,
        dayType: day.known ? day.dayType : [0, 6].indexOf(new Date(local.date + "T12:00:00Z").getUTCDay()) >= 0 ? "weekend" : "workday",
        workLocation: null,
        dayPart: day.part,
        freeDay: day.known ? day.dayType === "free" : null,
      }),
      morning: { headline: headlineValue, atmosphere: { phase: phase, sky: sky, key: skyPhase + "-" + sky }, advice: morningAdvice },
      weather: weather,
      mobility: mobilityValue,
      household: household,
      // News is real, stale or unavailable, never fictional: without a configuration the tab says what is needed.
      news: liveNews(live.news, now),
    });
    briefing.scenes = ["morning", "weather", "mobility", "household", "news"].filter(function (id) {
      return briefing[id] !== null && briefing[id] !== undefined;
    });
    return briefing;
  }

  H.briefing = { zoneParts: zoneParts, build: build, buildLive: buildLive, toMin: toMin, fromMin: fromMin, SCHEMA: SCHEMA, VERSION: VERSION };
})((window.Habiwise = window.Habiwise || {}));
