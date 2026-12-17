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
      return { id: a.id, name: a.name, minutes: a.minutes, deltaMinutes: a.minutes - minutes, segments: a.segments };
    }).sort(function (a, b) { return a.minutes - b.minutes; });
    var fastest = alternatives[0];
    var altGain = minutes - fastest.minutes;
    if (delay <= 8) {
      advice = { kind: "leave-relaxed", tone: "good", params: { minutes: minutes, latestDeparture: latest, scrapeMinutes: scrape || null } };
    } else if (delay < 20) {
      advice = { kind: "allow-extra", tone: "caution", params: { extraMinutes: delay, minutes: minutes, latestDeparture: latest, scrapeMinutes: scrape || null } };
    } else if (later) {
      advice = { kind: "work-home-first", tone: "alert", params: { departAt: later.at, minutes: later.minutes, savedMinutes: minutes - later.minutes } };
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
      journey: { minutes: minutes, normalMinutes: normal, delayMinutes: delay, arriveIfLeavingNow: fromMin(nowMin + minutes) },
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
    var base = { sunrise: s.solar.sunrise, sunset: s.solar.sunset, daylightSeconds: s.solar.daylightSeconds, daylightChangeSeconds: s.solar.daylightChangeSeconds };
    if (!live) {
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
        nowcast: { provenance: simulated("Gesimuleerde neerslagverwachting", asOf), intervalMinutes: 5, startsAt: s.time, intensityMmPerHour: s.weather.nowcast, anyPrecipitation: rainy },
        advice: outdoor.concat(rain ? [rain] : []),
        solar: solarBlock(s, options.live, options.today),
        radar: { provenance: { status: "unavailable", source: "KNMI-radar", asOf: null, reason: "planned" } },
      },
      mobility: mob,
      household: {
        provenance: simulated("Gesimuleerde dynamische tarieven", asOf),
        tariffs: {
          currency: "EUR",
          unit: "kWh",
          today: { status: "published", hourly: s.energy.today },
          tomorrow: { status: s.energy.tomorrow.status, publishedAround: "13:00", driver: s.energy.tomorrow.driver },
        },
        advice: householdOrder(waste, [dish, washer].filter(Boolean)),
        nowHour: Math.floor(nowMin / 60),
      },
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

  H.briefing = { build: build, toMin: toMin, fromMin: fromMin, SCHEMA: SCHEMA, VERSION: VERSION };
})((window.Habiwise = window.Habiwise || {}));
