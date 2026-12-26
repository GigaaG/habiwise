/*
 * Dutch presentation copy. Turns advice kinds and parameters from the briefing
 * into short, calm sentences. A native client would hold the same keys in a
 * String Catalog (Localizable.xcstrings).
 */
(function (H) {
  "use strict";

  var eur = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR", minimumFractionDigits: 2 });

  function money(x) { return eur.format(x); }
  var one = new Intl.NumberFormat("nl-NL", { maximumFractionDigits: 1 });
  function deg(x) {
    if (x === null || x === undefined) return "–";
    return (x < 0 ? "−" : "") + one.format(Math.abs(x)) + "°";
  }
  // Headlines speak in whole degrees; the weather scene keeps its decimal.
  function whole(x) {
    if (x === null || x === undefined) return "–";
    var r = Math.round(x);
    return (r < 0 ? "−" : "") + Math.abs(r) + "°";
  }
  function decimal(x) { return String(x).replace(".", ",").replace("-", "−"); }
  function list(items) {
    if (items.length <= 1) return items.join("");
    return items.slice(0, -1).join(", ") + " en " + items[items.length - 1];
  }
  function cap(text) { return text.charAt(0).toUpperCase() + text.slice(1); }
  function duration(seconds) {
    var m = Math.round(seconds / 60);
    return Math.floor(m / 60) + " u " + (m % 60) + " min";
  }
  function signedMinutes(seconds) {
    var m = Math.round(seconds / 60);
    if (m === 0) return "even lang als gisteren";
    return (m > 0 ? "+" : "−") + Math.abs(m) + " min t.o.v. gisteren";
  }

  var CONDITION = {
    clear: "Helder",
    "partly-cloudy": "Half bewolkt",
    cloudy: "Bewolkt",
    rain: "Regen",
    "heavy-rain": "Zware regen",
    fog: "Mist",
    snow: "Sneeuw",
  };

  var DEVELOPMENT = {
    "sunny-spells": "Opklaringen",
    sunny: "Zonnig",
    "clouding-over": "Meer bewolking",
    "rain-ends": "Regen stopt",
    "showers-return": "Weer buien",
    "above-freezing": "Boven nul",
    "freezing-again": "Weer vorst",
    "sunset-clear": "Heldere avond",
  };

  function greeting(hour) {
    if (hour < 5) return "Goedenacht";
    if (hour < 12) return "Goedemorgen";
    if (hour < 18) return "Goedemiddag";
    return "Goedenavond";
  }

  var FREE_DAY = {
    weekend: "Fijn weekend.",
    "day-off": "Fijne vrije dag.",
    "new-year": "Gelukkig nieuwjaar.",
    easter: "Fijne paasdagen.",
    "easter-monday": "Fijne paasdagen.",
    "kings-day": "Fijne Koningsdag.",
    "liberation-day": "Fijne Bevrijdingsdag.",
    ascension: "Fijne Hemelvaartsdag.",
    "whit-sunday": "Fijne pinksterdagen.",
    "whit-monday": "Fijne pinksterdagen.",
    christmas: "Fijne kerstdagen.",
    "boxing-day": "Fijne kerstdagen.",
  };

  var HOLIDAY = {
    "new-year": "nieuwjaarsdag", easter: "eerste paasdag", "easter-monday": "tweede paasdag", "kings-day": "Koningsdag",
    ascension: "Hemelvaartsdag", "whit-sunday": "eerste pinksterdag", "whit-monday": "tweede pinksterdag",
    christmas: "eerste kerstdag", "boxing-day": "tweede kerstdag", "liberation-day": "Bevrijdingsdag",
  };
  var WEEKDAY = { mon: "maandag", tue: "dinsdag", wed: "woensdag", thu: "donderdag", fri: "vrijdag", sat: "zaterdag", sun: "zondag" };

  // The evening headline looks at tomorrow; only a covered forecast is described.
  function tomorrow(p) {
    var free = !p.free ? "" : HOLIDAY[p.reason] ? " Morgen is het " + HOLIDAY[p.reason] + "." : p.reason === "day-off" ? " Morgen ben je vrij." : " Morgen is het " + (WEEKDAY[p.weekday] || "een vrije dag") + ".";
    if (!p.known) return "Voor morgen is nog geen weersverwachting." + free;
    var sky = p.rain ? "regen" + (p.rainFrom ? " vanaf " + p.rainFrom : "") : (CONDITION[p.condition] || "Rustig").toLowerCase();
    return "Morgen " + sky + ", " + (whole(p.minC) === whole(p.maxC) ? whole(p.maxC) : whole(p.minC) + " tot " + whole(p.maxC)) + "." + free;
  }

  function headline(h) {
    var p = h.params;
    switch (h.kind) {
      case "traffic": return "Ongeval op de " + (p.road || "route") + ". Werk eerst even thuis.";
      case "frost": return p.later ? "Vorst tot " + whole(p.minC) + ". Kans op gladheid." : "Vriezend koud, kans op gladheid. Neem de tijd.";
      case "weather-unavailable": return "Er is nu geen actuele weersverwachting.";
      case "weather-stale": return "De weersverwachting is verouderd. Ververs de momentopname.";
      case "rain": return p.dryFrom ? "Natte start, vanaf " + p.dryFrom + " wordt het droog." : "Een natte dag. Houd een jas bij de hand.";
      case "waste": return "Vandaag wordt de " + p.label + " opgehaald.";
      case "weekend": return "Fijn weekend. Helder weer en geen haast.";
      case "free-day": return (FREE_DAY[p.reason] || FREE_DAY.weekend) + " " + (CONDITION[p.condition] || "Rustig") + " en droog, " + (p.later || p.nowC === undefined || p.nowC === null ? "later tot " + whole(p.maxC) : "nu " + whole(p.nowC)) + ".";
      case "tomorrow": return tomorrow(p);
      case "home": return "Thuiswerkdag. Rond de middag is stroom goedkoop.";
      default: return (CONDITION[p.condition] || "Rustig") + " en droog, " + (p.later || p.nowC === undefined || p.nowC === null ? "later tot " + whole(p.maxC) : "nu " + whole(p.nowC)) + ".";
    }
  }

  var CLOTHING = {
    arctic: "Winterjas, muts en sjaal",
    winter: "Warme winterjas",
    warm: "Warme jas",
    light: "Lichte jas of trui",
    none: "Geen jas nodig",
  };
  var EXTRA = { gloves: "handschoenen", hat: "muts", scarf: "sjaal", waterproof: "iets waterdichts" };

  // Returns { title, detail, why } for one advice object.
  // The morning cards give the practical moment to act; savings stay on the
  // household scene and in the "Waarom" explanation.
  var MORNING_DETAIL = {
    "dishwasher-delay": function (p) { return "Dan klaar om " + p.finishAt + (p.beforeDinner ? ", ruim voor het eten." : "."); },
    "dishwasher-anytime": function (p) {
      return p.beforeDinner === false ? "Start je om " + p.startAt + ", dan is hij om " + p.finishAt + " klaar." : "Klaar vóór " + p.readyBefore + ".";
    },
    "dishwasher-solar": function (p) { return "Dan klaar om " + p.finishAt + planTail(p) + "."; },
    "washer-solar": function (p) { return "Dan klaar om " + p.finishAt + planTail(p) + "."; },
    "dryer-today": function (p) { return "Dan klaar om " + p.finishAt + planTail(p) + "."; },
    "robot-vacuum-today": function (p) { return "Klaar om " + p.finishAt + planTail(p) + "."; },
    "washer-postpone": function (p, a) {
      return a.certainty === "known" && p.tomorrowStartAt ? "Morgen om " + p.tomorrowStartAt + " starten." : "Morgen starten is naar verwachting voordeliger.";
    },
  };

  // The plan weighs the cost of the whole programme (purchase price, and the feed-in
  // value of solar power it replaces). The card never states a saving.
  function planTail(p) {
    return p.solar && p.solar.covers ? ", grotendeels op zonnestroom" : "";
  }
  function planWhy(a) {
    var known = a.reason && a.reason.params && a.reason.params.feedInKnown;
    return "Habiwise rekent de kosten van het hele programma door, per kwartier: stroom van het net tegen de inkoopprijs, en zonnestroom tegen wat terugleveren had opgeleverd. " +
      "Het gebruik van het huis (basis, koken) en de aansluiting zijn meegenomen, zodat zware apparaten om de beurt gaan. " +
      (known ? "De terugleverprijs is een aanname op basis van de marktprijs en nog niet door Zonneplan bevestigd. " : "De terugleverprijs is niet bekend, dus zonnestroom telt hier als gratis. ") +
      "De opbrengst is berekend, niet gemeten.";
  }

  function morningAdvice(a) {
    var copy = advice(a);
    var detail = MORNING_DETAIL[a.kind];
    return detail ? Object.assign({}, copy, { detail: detail(a.params, a) }) : copy;
  }

  function advice(a) {
    var p = a.params;
    switch (a.kind) {
      case "clothing": {
        var extras = p.extras.filter(function (e) { return !(p.level === "arctic" && (e === "hat" || e === "scarf")); })
          .map(function (e) { return EXTRA[e]; });
        return {
          title: CLOTHING[p.level],
          detail: "Voelt als " + deg(p.feelsLikeC) + "." + (extras.length ? " Denk aan " + list(extras) + "." : ""),
          why: "Gebaseerd op de gevoelstemperatuur van " + deg(p.feelsLikeC) + " en windkracht " + p.windBft + " uit het " + p.windDirection + ".",
        };
      }
      case "umbrella":
        return {
          title: "Neem een paraplu mee",
          detail: "Regen tussen " + p.from + " en " + p.until + ".",
          why: "Er wordt tot " + decimal(p.maxMm) + " mm per uur verwacht" +
            (a.reason.params.probability === "unavailable" ? " door het weermodel. Een neerslagkans is niet beschikbaar." : ", met een kans van minstens 50%."),
        };
      case "raincoat":
        return {
          title: "Regenjas in plaats van paraplu",
          detail: "Buien tot " + p.until + ", windkracht " + p.windBft + ".",
          why: "Bij windkracht " + p.windBft + " waait een paraplu snel om. Tot " + decimal(p.maxMm) + " mm per uur verwacht.",
        };
      case "frost":
        return {
          title: p.slipperyRisk === "high" ? "Kans op gladheid" : p.at ? "Vorst rond " + p.at : "Vorst vannacht",
          detail: (p.surfaceTemperatureC !== null ? "Wegdek " + deg(p.surfaceTemperatureC) + ". " : "Minimaal " + deg(p.minC) + ". ") +
            (p.scrapeMinutes ? "Reken " + p.scrapeMinutes + " min extra voor ijskrabben." : "Pas op op de fiets."),
          why: a.reason.kind === "air-temperature"
            ? "De luchttemperatuur zakt tot " + deg(p.minC) + ". Wegdektemperaturen zijn niet beschikbaar, dus gladheid is mogelijk maar niet gemeten."
            : "Een wegdek onder nul maakt vooral niet-gestrooide wegen en fietspaden glad. De temperatuur komt vandaag nauwelijks boven nul.",
        };
      case "waste":
      case "waste-out":
        return {
          title: "Zet de " + p.container + " buiten",
          detail: p.label + " wordt vandaag opgehaald. Vóór " + p.outBy + " aan de straat.",
          why: "Vandaag staat een " + p.label + "-inzameling op de kalender. Nog " + p.minutesLeft + " minuten tot " + p.outBy + ".",
        };
      case "leave-relaxed":
        return {
          title: p.latestDeparture ? "Vertrek uiterlijk " + p.latestDeparture : "Normale reistijd",
          detail: "Reistijd " + p.minutes + " min, zoals gewoonlijk." + (p.scrapeMinutes ? " Inclusief tijd om te krabben." : ""),
          why: "Het verkeer is normaal voor dit tijdstip." + (a.reason.params.commitmentAt ? " Zo ben je ruim op tijd voor je eerste afspraak om " + a.reason.params.commitmentAt + "." : ""),
        };
      case "allow-extra":
        return {
          title: "Reken op " + p.extraMinutes + " min extra",
          detail: (p.latestDeparture ? "Vertrek uiterlijk " + p.latestDeparture + ". " : "") + "Reistijd nu " + p.minutes + " min.",
          why: "Het is drukker dan normaal." + (p.scrapeMinutes ? " Er is " + p.scrapeMinutes + " minuten extra gerekend om de ruiten vrij te maken." : "") +
            (a.reason.params.commitmentAt ? " Je eerste afspraak is om " + a.reason.params.commitmentAt + "." : ""),
        };
      case "work-home-first":
        return {
          title: "Werk eerst thuis, vertrek om " + p.departAt,
          detail: p.soonerMinutes >= 5
            ? "Aankomst " + p.arriveAt + ", " + p.soonerMinutes + " min eerder dan nu vertrekken."
            : p.minutes + " min onderweg, aankomst " + p.arriveAt + ": niet eerder.",
          why: "Een bevestigd ongeval zorgt nu voor veel vertraging. De verwachting is dat het rond " + p.departAt + " weer normaal rijdt, op tijd voor je afspraak van " + a.reason.params.commitmentAt + ".",
        };
      case "take-alternative":
        return {
          title: "Neem de route " + p.route.toLowerCase(),
          detail: p.minutes + " min, " + p.savedMinutes + " min sneller.",
          why: "De gebruikelijke route is fors vertraagd en de alternatieve route is merkbaar sneller.",
        };
      case "leave-now":
        return {
          title: "Vertrek nu",
          detail: p.minutes + " min onderweg, aankomst " + p.arriveAt + ".",
          why: "Later vertrekken levert naar verwachting geen tijdwinst op.",
        };
      case "dishwasher-delay":
        return {
          title: "Vaatwasser om " + p.startAt + " starten",
          detail: "Dan klaar om " + p.finishAt + (p.beforeDinner ? ", ruim voor het eten" : "") + ". Bespaart " + money(p.savingsEur) + ".",
          why: (p.beforeDinner
            ? "Dit is het goedkoopste moment van vandaag waarop hij voor " + p.readyBefore + " klaar is."
            : "Vóór " + p.readyBefore + " klaar zijn lukt niet meer. Dit is het goedkoopste moment waarop hij vandaag nog klaar is.") +
            " Op basis van de gepubliceerde tarieven van vandaag." + " Gebruik de uitgestelde start.",
        };
      case "dishwasher-solar":
        return {
          title: "Start om " + p.startAt,
          detail: "Dan klaar om " + p.finishAt + planTail(p) + ".",
          why: planWhy(a),
        };
      case "washer-solar":
        return {
          title: "Start om " + p.startAt,
          detail: "Dan klaar om " + p.finishAt + planTail(p) + ".",
          why: planWhy(a),
        };
      case "dryer-today":
        return {
          title: "Start om " + p.startAt,
          detail: "Dan klaar om " + p.finishAt + planTail(p) + ".",
          why: planWhy(a),
        };
      case "robot-vacuum-today":
        return {
          title: "Start om " + p.startAt,
          detail: "Klaar om " + p.finishAt + planTail(p) + ".",
          why: planWhy(a),
        };
      case "dishwasher-anytime":
        return {
          title: "Vaatwasser: start wanneer het uitkomt",
          detail: (p.beforeDinner === false ? "Start je om " + p.startAt + ", dan is hij om " + p.finishAt + " klaar." : "Klaar vóór " + p.readyBefore + ".") +
            " Wachten scheelt minder dan " + money(0.05) + ".",
          why: (p.beforeDinner === false ? "Vóór " + p.readyBefore + " klaar zijn lukt niet meer. " : "") +
            "De gepubliceerde tarieven van vandaag liggen dicht bij elkaar.",
        };
      case "washer-postpone":
        if (a.certainty === "known") {
          return {
            title: "Was kan tot morgen wachten",
            detail: "Morgen om " + p.tomorrowStartAt + " starten" + (p.benefitEur ? " scheelt ongeveer " + money(p.benefitEur) + "." : "."),
            why: "De tarieven van morgen zijn al gepubliceerd en duidelijk lager. Dit is geen verwachting maar een vaststaand tarief.",
          };
        }
        return {
          title: "Was kan tot morgen wachten",
          detail: "Naar verwachting ongeveer " + money(p.benefitEur) + " voordeliger.",
          why: "Morgen wordt " + (DRIVER[p.driver] || "ander weer") + " verwacht, wat stroom meestal goedkoper maakt. De tarieven van morgen zijn nog niet bekend: ze verschijnen rond 13:00. Dit is een verwachting, geen vaststaand tarief.",
        };
      case "washer-today": {
        var whyTomorrow = {
          published: "Ook met de gepubliceerde tarieven van morgen levert wachten hooguit " + money(p.benefitEur || 0) + " op.",
          "not-published": "Dit is het goedkoopste moment van vandaag. De tarieven van morgen zijn nog niet gepubliceerd; ze verschijnen rond 13:00.",
          unknown: "Dit is het goedkoopste moment van vandaag. Of de tarieven van morgen al bekend zijn, is onzeker: de prijsgegevens zijn verouderd.",
        }[p.tomorrowStatus];
        return {
          title: "Wasmachine vandaag om " + p.startAt,
          detail: "Dan klaar om " + p.finishAt + "." + (whyTomorrow ? "" : " Wachten op morgen loont nauwelijks."),
          why: (whyTomorrow || "Uitstellen tot morgen levert naar verwachting hooguit " + money(p.benefitEur || 0) + " op. Dat is te weinig om de was te laten liggen. De tarieven van morgen zijn nog niet gepubliceerd."),
        };
      }
      case "dry-from":
        return {
          title: "Droog vanaf " + p.at,
          detail: "Wie kan wachten, blijft droog.",
          why: "Volgens de neerslagverwachting voor de komende twee uur trekken de buien rond " + p.at + " weg.",
        };
      case "outdoor-window":
        return {
          title: "Naar buiten tussen " + p.from + " en " + p.until,
          detail: "Droog en licht, tot " + deg(p.temperatureC) + ".",
          why: "Het langste droge moment met daglicht, rond het warmste deel van de dag.",
        };
      default:
        if (a.kind.indexOf("commute-") === 0) return commuteAdvice(a);
        return { title: a.kind, detail: "", why: "" };
    }
  }

  // ---- commute advice (real data from habiwise.departure_advisor) ----------------
  // Situation kinds as reported by NDW, singular and plural.
  var SITUATION = {
    jam: ["file", "files"],
    accident: ["ongeval", "ongevallen"],
    obstruction: ["obstakel", "obstakels"],
    closure: ["afsluiting", "afsluitingen"],
    lane_restriction: ["rijstrookbeperking", "rijstrookbeperkingen"],
    speed_limit: ["snelheidsbeperking", "snelheidsbeperkingen"],
    roadwork: ["werk aan de weg", "wegwerkzaamheden"],
  };

  function situations(pairs) {
    return list(pairs.map(function (x) {
      var names = SITUATION[x[0]] || [x[0], x[0]];
      return x[1] + " " + (x[1] === 1 ? names[0] : names[1]);
    }));
  }

  // What is known about the cause. Never presented as proven.
  function causeText(c) {
    if (!c || c.status === "none") return "";
    if (c.status === "events_unavailable") return "Verkeersmeldingen zijn niet beschikbaar, dus de oorzaak van de vertraging is onbekend.";
    var text = c.status === "possible"
      ? "Gemeld op je route in jouw richting: " + situations(c.reported) + ". Dat kan de vertraging verklaren, maar is niet bewezen."
      : "Geen melding op je route verklaart de vertraging: de oorzaak is onbekend.";
    if (c.unconfirmed) text += " " + c.unconfirmed + (c.unconfirmed === 1 ? " melding" : " meldingen") + " met onbekende richting " + (c.unconfirmed === 1 ? "telt" : "tellen") + " niet mee.";
    return text;
  }

  function deadlineText(p) {
    if (p.lateByMinutes === null || p.lateByMinutes === undefined) return "";
    return p.lateByMinutes > 0
      ? "Je komt " + p.lateByMinutes + " min na je uiterste aankomst van " + p.latestArrival + "."
      : "Je bent " + (-p.lateByMinutes) + " min voor je uiterste aankomst van " + p.latestArrival + " er.";
  }

  function commuteAdvice(a) {
    var p = a.params;
    var tail = [causeText(p.cause), deadlineText(p)].filter(Boolean).join(" ");
    var versus = p.delayMinutes === null ? "" : p.delayMinutes >= 3 ? ", " + p.delayMinutes + " min langzamer dan gebruikelijk" : p.delayMinutes <= -3 ? ", " + (-p.delayMinutes) + " min sneller dan gebruikelijk" : ", zoals gebruikelijk";
    switch (a.kind) {
      case "commute-leave-now":
        return { title: "Vertrek nu", detail: p.minutes + " min onderweg, aankomst " + p.arriveAt + versus + ".",
          why: "Een andere route of later vertrekken levert geen merkbaar eerdere aankomst op. " + tail };
      case "commute-alternative":
        return { title: "Neem de route via " + p.route, detail: p.minutes + " min, aankomst " + p.arriveAt + ", " + p.soonerMinutes + " min eerder.",
          why: "Op de gebruikelijke route kom je later aan (" + p.baseArriveAt + "). " + tail };
      case "commute-later":
        return { title: "Werk eerst thuis, vertrek om " + p.departAt,
          detail: p.soonerMinutes >= 5
            ? "Aankomst " + p.arriveAt + ", " + p.soonerMinutes + " min eerder dan nu vertrekken."
            : p.minutes + " min onderweg, aankomst " + p.arriveAt + ": niet eerder.",
          why: (p.soonerMinutes >= 5 ? "Later vertrekken levert een eerdere aankomst op." : "Een kortere rit is geen eerdere aankomst. Je vermijdt vooral een slechte rit.") +
            (p.sameRoads ? "" : " De route kan afwijken van de route van nu.") + " " + tail };
      case "commute-delays":
        return { title: "Reken op flinke vertraging", detail: p.minutes + " min onderweg, aankomst " + p.arriveAt + versus + ".",
          why: "Geen andere route of latere start levert een merkbaar eerdere aankomst op. " + tail };
      case "commute-stale":
        return { title: "Reistijd verouderd", detail: "Berekend om " + p.calculatedAt + ": toen " + p.minutes + " min voor vertrek " + p.departAt + ".",
          why: "Een vertrekadvies geldt voor het moment van berekenen. Het advies wordt weer actueel zodra de reistijd is ververst." };
      default:
        return { title: a.kind, detail: "", why: "" };
    }
  }

  var CERTAINTY = {
    known: "Zeker",
    expected: "Verwachting",
    suspected: "Vermoeden",
  };

  // Traffic events share one sentence pattern. A suspected explanation says
  // "mogelijk" in its own words instead of carrying a separate badge.
  var EVENT = {
    incident: "Ongeval",
    roadworks: "Werk aan de weg",
    congestion: "Spits",
    suspected: "Mogelijke verklaring",
    reported: "Gemeld op je route",
  };

  function eventCopy(e) {
    var delay = e.delayMinutes ? "+" + e.delayMinutes + " min · " : "";
    switch (e.kind) {
      case "reported": return {
        title: cap(e.kinds.map(function (k) { return (SITUATION[k] || [k])[0]; }).join(", ")) + " gemeld op je route",
        detail: e.queueM ? "File van circa " + (e.queueM >= 1000 ? String(Math.round(e.queueM / 100) / 10).replace(".", ",") + " km" : e.queueM + " m") : e.delayed ? "Gemeld door de wegbeheerder" : "Nu geen merkbare vertraging",
      };
      case "incident": return { title: "Ongeval op de " + e.road, detail: delay + e.location };
      case "roadworks": return { title: "Werk aan de weg op de " + e.road, detail: delay + e.location };
      case "congestion": return { title: "Normale spits op de " + e.road, detail: delay + e.location };
      default: return { title: e.detail || "Mogelijk drukker dan normaal", detail: delay + e.road + " · " + e.location };
    }
  }

  var PROVENANCE = {
    real: "Lokaal berekend",
    stale: "Verouderd",
    unavailable: "Niet beschikbaar",
    simulated: "Gesimuleerd",
  };

  var UNAVAILABLE_REASON = {
    "missing-coordinates": "Zonnetijden zijn nog niet beschikbaar.",
    "missing-home": "Er is nog geen woning ingesteld.",
    "missing-snapshot": "Er zijn nog geen gegevens beschikbaar.",
    planned: "Komt in een volgende versie.",
    "not-refreshed": "De weersverwachting is nog niet beschikbaar.",
    expired: "De weersverwachting is verlopen en wordt nog niet ververst.",
    "home-changed": "De weersverwachting hoort bij een andere woning en wordt niet getoond.",
    "no-cache": "De stroomprijzen zijn nog niet beschikbaar.",
    "not-selected": "Er is nog geen Zonneplan-huishouden gekozen.",
    "no-current-prices": "De stroomprijzen zijn verouderd en gelden niet meer.",
    "cache-invalid": "Het Zonneplan-bestand is onleesbaar en is ongewijzigd gelaten.",
    "clock-before-cache": "De klok staat vóór het tijdstip van de opgeslagen prijzen.",
  };

  // Precipitation and radar: reasons and the practical statement.
  var RADAR_REASON = {
    "missing-snapshot": "De radar is nog niet beschikbaar.",
    "not-refreshed": "De radar is nog niet beschikbaar.",
    expired: "De laatste radarverwachting is verlopen.",
    clock: "De klok klopt niet met de opgeslagen radargegevens.",
    "home-changed": "De radar hoort bij een andere woning of instelling en wordt niet getoond.",
    demo: "De radar toont alleen echte gegevens en is in dit scenario niet beschikbaar.",
  };

  function clock(iso) { return iso ? iso.slice(11, 16) : null; }
  function minutesBetween(iso, nowMs) { return Math.max(0, Math.round((Date.parse(iso) - nowMs) / 60000)); }
  var CLASS_WORD = { light: "licht", moderate: "matig", heavy: "zwaar" };

  /** rain(advice, nowMs) -> { title, detail, tone } for the precipitation statement. */
  function rain(a, nowMs) {
    var peak = a.intensity ? "regen (piek: " + CLASS_WORD[a.intensity] + ")" : "regen";
    switch (a.code) {
      case "dry":
        return { tone: "good", title: "Naar verwachting droog tot " + clock(a.until) + ".", detail: "Volgens de radar valt er in deze periode geen regen op jouw plek." };
      case "rain-expected": {
        var m = minutesBetween(a.startsAt, nowMs);
        return {
          tone: "caution",
          title: m <= 5 ? "Zo meteen regen." : "Over " + m + " minuten regen.",
          detail: (m > 5 ? "Naar verwachting droog tot " + clock(a.startsAt) + ". " : "") + (a.endsAt ? "Daarna " + peak + " tot " + clock(a.endsAt) + "." : "Daarna " + peak + "."),
        };
      }
      case "raining": {
        if (!a.endsAt) return { tone: "caution", title: "Het blijft minstens tot " + clock(a.until) + " regenen.", detail: "Nu " + peak + "; de verwachting kent daarna geen droge periode meer." };
        var wait = minutesBetween(a.endsAt, nowMs);
        return {
          tone: "caution",
          title: wait <= 30 ? "Wacht nog " + wait + " minuten voordat je naar buiten gaat." : "Regen tot " + clock(a.endsAt) + ".",
          detail: "Nu " + peak + "; volgens de radar is het om " + clock(a.endsAt) + " droog.",
        };
      }
      case "incomplete":
        return {
          tone: "info",
          title: a.state === "raining" ? "Regen, einde nog niet te zeggen." : "Droog tot minstens " + clock(a.knownUntil) + ".",
          detail: "Daarna ontbreken radargegevens, dus geen verwachting.",
        };
      default:
        return { tone: "info", title: "Geen neerslagadvies.", detail: "De radargegevens zijn nu niet compleet genoeg." };
    }
  }

  var NEWS_REASON = {
    default: "Het nieuws is nu niet beschikbaar. Er worden geen voorbeeldberichten getoond.",
    "not-refreshed": "Er is nog geen nieuws opgehaald.",
    "no-recent-articles": "Er zijn geen recente berichten.",
    expired: "Het laatst opgehaalde nieuws is te oud om te tonen.",
  };

  var MOBILITY_REASON = {
    "not-configured": "Er is nog geen woon-werkroute ingesteld.",
    "not-refreshed": "De reistijd is nog niet beschikbaar.",
    expired: "De reistijd is verlopen en wordt nog niet ververst.",
    clock: "De klok staat vóór het tijdstip van de opgeslagen reistijd.",
  };

  // The first scene is the briefing of the moment; its name follows the part of the day.
  var DAY_PART = { night: "Nacht", morning: "Ochtend", midday: "Middag", dinner: "Avond", evening: "Avond" };

  var SCENES = {
    morning: "Ochtend",
    weather: "Weer",
    mobility: "Onderweg",
    household: "Thuis",
    news: "Nieuws",
  };

  var DRIVER = {
    wind: "veel wind",
    cloud: "bewolking",
    cold: "kou",
    similar: "vergelijkbaar weer",
  };

  H.nl = {
    money: money,
    deg: deg,
    decimal: decimal,
    duration: duration,
    signedMinutes: signedMinutes,
    cap: cap,
    list: list,
    greeting: greeting,
    headline: headline,
    advice: advice,
    morningAdvice: morningAdvice,
    condition: function (c) { return c ? CONDITION[c] || c : "Onbekend"; },
    development: function (d) { return DEVELOPMENT[d] || d; },
    certainty: CERTAINTY,
    event: EVENT,
    eventCopy: eventCopy,
    situations: situations,
    causeText: causeText,
    SITUATION: SITUATION,
    provenance: PROVENANCE,
    unavailableReason: UNAVAILABLE_REASON,
    radarReason: RADAR_REASON,
    rain: rain,
    mobilityReason: MOBILITY_REASON,
    newsReason: NEWS_REASON,
    scenes: SCENES,
    sceneName: function (id, dayPart) { return id === "morning" && dayPart ? DAY_PART[dayPart] || SCENES.morning : SCENES[id]; },
    driver: DRIVER,
  };
})((window.Habiwise = window.Habiwise || {}));
