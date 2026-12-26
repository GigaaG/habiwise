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

  // The greeting follows the same day part as the first tab ("Avond" from the start of dinner),
  // so the two never disagree; without a known day part it falls back to the clock.
  var PART_GREETING = { night: "Goedenacht", morning: "Goedemorgen", midday: "Goedemiddag", dinner: "Goedenavond", evening: "Goedenavond" };
  function greeting(hour, part) {
    if (part && PART_GREETING[part]) return PART_GREETING[part];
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
    var free = !p.free ? "" : HOLIDAY[p.reason] ? " Dan is het " + HOLIDAY[p.reason] + "." : p.reason === "day-off" ? " Morgen ben je vrij." : " Dan is het " + (WEEKDAY[p.weekday] || "een vrije dag") + ".";
    if (!p.known) return "Voor morgen is nog geen weersverwachting." + free;
    var sky = p.rain ? "regen" + (p.rainFrom ? " vanaf " + p.rainFrom : "") : (CONDITION[p.condition] || "Rustig").toLowerCase();
    return "Morgen " + sky + ", " + (whole(p.minC) === whole(p.maxC) ? whole(p.maxC) : whole(p.minC) + " tot " + whole(p.maxC)) + "." + free;
  }

  // What the service knows beats what the snapshot can say: still fetching, not set up,
  // not working now and switched off are four different things. [title, detail]
  var SERVICE_TEXT = {
    weather: {
      starting: ["Habiwise haalt het weer op.", ""],
      setup: ["Stel je huis in op je iPhone.", ""],
      problem: ["Het weer lukt nu niet. Habiwise probeert het zo opnieuw.", ""],
      off: ["Het weer staat uit. Zet het aan op je iPhone.", ""],
    },
    prices: {
      starting: ["De stroomprijzen worden opgehaald.", ""],
      setup: ["Koppel Zonneplan voor stroomprijzen", "Open Habiwise op je iPhone en kies Zonneplan."],
      problem: ["De stroomprijzen lukken nu niet. Habiwise probeert het zo opnieuw.", ""],
      off: ["Stroomprijzen staan uit", "Zet Zonneplan aan op je iPhone."],
    },
    news: {
      starting: ["Het nieuws wordt opgehaald.", ""],
      setup: ["Zet nieuws aan op je iPhone.", ""],
      problem: ["Het nieuws lukt nu niet. Habiwise probeert het zo opnieuw.", ""],
      off: ["Zet nieuws aan op je iPhone.", ""],
    },
  };

  function headline(h) {
    var p = h.params;
    switch (h.kind) {
      case "traffic": return "Ongeval op de " + (p.road || "route") + ". Werk eerst even thuis.";
      case "frost": return p.later ? "Vorst tot " + whole(p.minC) + ". Kans op gladheid." : "Vriezend koud, kans op gladheid. Neem de tijd.";
      case "weather-unavailable": return p.state && SERVICE_TEXT.weather[p.state] ? SERVICE_TEXT.weather[p.state][0] : "Er is nu geen actuele weersverwachting.";
      case "weather-stale": return p.offline ? "De weersverwachting is verouderd: er is geen internet." : p.served ? "De weersverwachting is verouderd. Habiwise probeert het opnieuw." : "De weersverwachting is verouderd. Ververs de momentopname.";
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
  // ---- appliance cards ---------------------------------------------------------
  // One shape for every machine: "<Apparaat> om <tijd>" and a line that gives the
  // reason the planner knows, then when it is done: "Goedkoopste stroom, klaar om
  // 14:00" or "Vooral eigen zon, klaar om 15:00". Savings stay on Thuis.
  var APPLIANCE = { dishwasher: "Vaatwasser", washer: "Wasmachine", dryer: "Droger", "robot-vacuum": "Robotstofzuiger" };
  function machine(kind) { return APPLIANCE[kind.replace(/-(delay|anytime|solar|today|planned|postpone)$/, "")]; }
  function at(p, time, day) {
    // "om 12:00"; after midnight "morgen om 12:00", or "vannacht om 01:00" in the small hours.
    var clock = String(time).replace(" (morgen)", "");
    if ((day || p.startDay) !== "tomorrow") return "om " + clock;
    return (Number(clock.slice(0, 2)) < 6 ? "vannacht om " : "morgen om ") + clock;
  }
  // "Goedkoopste stroom" only when nothing cheaper was left out (quiet hours exclude the night).
  // "Goedkoopste stroom" only when nothing cheaper exists in the shown period; a run held inside a
  // habit window is "Goedkoopste moment vanavond" (the part of the day it starts in).
  function startPart(p) {
    var h = Number(String(p.startAt).slice(0, 2));
    var tomorrow = p.startDay === "tomorrow";
    if (h < 6) return "vannacht";
    if (h < 12) return tomorrow ? "morgenochtend" : "vanochtend";
    if (h < 18) return tomorrow ? "morgenmiddag" : "vanmiddag";
    return tomorrow ? "morgenavond" : "vanavond";
  }
  function cheapest(p) {
    if (p.daytimeOnly) return "Goedkoopst overdag";
    return p.windowLimited && p.startAt ? "Goedkoopste moment " + startPart(p) : "Goedkoopste stroom";
  }
  function planned(a) {
    var p = a.params;
    var reason = p.solar && p.solar.covers ? "Vooral eigen zon" : cheapest(p);
    return {
      title: machine(a.kind) + " " + at(p, p.startAt),
      detail: reason + ", klaar om " + String(p.finishAt).replace(" (morgen)", "") + (p.finishDay === "tomorrow" && p.startDay !== "tomorrow" ? " (morgen)" : "") + ".",
      why: planWhy(a),
    };
  }
  var PLANNED_KINDS = ["dishwasher-solar", "washer-solar", "dryer-today", "robot-vacuum-today", "dishwasher-planned", "washer-planned"];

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

  // The cards on the first scene use the same wording as Thuis.
  // Amounts are for Thuis; the first scene says what to do and why.
  function morningAdvice(a) {
    return advice(a, true);
  }

  function advice(a, brief) {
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
          detail: (p.surfaceTemperatureC !== null ? "Wegdek " + deg(p.surfaceTemperatureC) + ". " : "Minimaal " + whole(p.minC) + ". ") +
            (p.scrapeMinutes ? "Reken " + p.scrapeMinutes + " min extra voor ijskrabben." : "Pas op op de fiets."),
          why: a.reason.kind === "air-temperature"
            ? "De luchttemperatuur zakt tot " + whole(p.minC) + ". Wegdektemperaturen zijn niet beschikbaar, dus gladheid is mogelijk maar niet gemeten."
            : "Een wegdek onder nul maakt vooral niet-gestrooide wegen en fietspaden glad. De temperatuur komt vandaag nauwelijks boven nul.",
        };
      case "waste-out":
        if (p.when) return wasteCard(p);
      // falls through: the demonstration card
      case "waste":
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
          title: "Vaatwasser " + at(p, p.startAt),
          detail: cheapest(p) + ", klaar om " + p.finishAt + "." + (brief ? "" : " Bespaart " + money(p.savingsEur) + "."),
          why: (p.beforeDinner
            ? "Dit is het goedkoopste moment van vandaag waarop hij voor " + p.readyBefore + " klaar is."
            : p.readyBeforeDay === "tomorrow"
            ? "Volgens jullie gewoonte moet hij morgen om " + p.readyBefore + " klaar zijn. Dit is het goedkoopste moment daarvoor."
            : "Vóór " + p.readyBefore + " klaar zijn lukt niet meer. Dit is het goedkoopste moment waarop hij vandaag nog klaar is.") +
            " Op basis van de gepubliceerde tarieven van vandaag." + " Gebruik de uitgestelde start.",
        };
      case "dishwasher-anytime":
        return {
          title: "Vaatwasser kan nu aan",
          detail: "Prijzen liggen dicht bij elkaar, klaar om " + p.finishAt + ".",
          why: (p.beforeDinner === false && p.readyBeforeDay !== "tomorrow" ? "Vóór " + p.readyBefore + " klaar zijn lukt niet meer. " : "") +
            "De gepubliceerde tarieven van vandaag liggen dicht bij elkaar.",
        };
      case "washer-postpone":
        if (a.certainty === "known") {
          return {
            title: "Wasmachine " + at(p, p.tomorrowStartAt, "tomorrow"),
            detail: cheapest(p) + (!brief && p.benefitEur ? ", scheelt ongeveer " + money(p.benefitEur) : "") + ".",
            why: "De tarieven van morgen zijn al gepubliceerd en duidelijk lager. Dit is geen verwachting maar een vaststaand tarief.",
          };
        }
        return {
          title: "Wasmachine liever morgen",
          detail: brief ? "Morgen is stroom naar verwachting goedkoper." : "Naar verwachting ongeveer " + money(p.benefitEur) + " voordeliger.",
          why: "Morgen wordt " + (DRIVER[p.driver] || "ander weer") + " verwacht, wat stroom meestal goedkoper maakt. De tarieven van morgen zijn nog niet bekend: ze verschijnen rond 13:00. Dit is een verwachting, geen vaststaand tarief.",
        };
      case "washer-today": {
        var whyTomorrow = {
          published: "Ook met de gepubliceerde tarieven van morgen levert wachten hooguit " + money(p.benefitEur || 0) + " op.",
          "not-published": "Dit is het goedkoopste moment van vandaag. De tarieven van morgen zijn nog niet gepubliceerd; ze verschijnen rond 13:00.",
          unknown: "Dit is het goedkoopste moment van vandaag. Of de tarieven van morgen al bekend zijn, is onzeker: de prijsgegevens zijn verouderd.",
        }[p.tomorrowStatus];
        return {
          title: "Wasmachine " + at(p, p.startAt),
          detail: cheapest(p) + ", klaar om " + p.finishAt + ".",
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
        if (PLANNED_KINDS.indexOf(a.kind) >= 0) return planned(a);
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

  // ---- waste calendar ---------------------------------------------------------
  var DAY = ["zondag", "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag"];
  var MONTH = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"];
  function dateParts(date) {
    var d = new Date(Date.UTC(Number(date.slice(0, 4)), Number(date.slice(5, 7)) - 1, Number(date.slice(8, 10))));
    return { weekday: DAY[d.getUTCDay()], day: d.getUTCDate(), month: MONTH[d.getUTCMonth()] };
  }
  /** "Vandaag", "Morgen", else "di 5 jan": the label of a collection day. */
  function wasteDay(date, diff) {
    if (diff === 0) return "Vandaag";
    if (diff === 1) return "Morgen";
    var d = dateParts(date);
    return cap(d.weekday.slice(0, 2)) + " " + d.day + " " + d.month.slice(0, 3);
  }
  function wasteDate(date) {
    var d = dateParts(date);
    return d.weekday + " " + d.day + " " + d.month;
  }
  function wasteCard(p) {
    var many = p.names.length > 1;
    var staleNote = p.staleDays ? ", volgens een schema van " + p.staleDays + (p.staleDays === 1 ? " dag" : " dagen") + " oud" : "";
    var when = p.when === "tonight" ? "morgen" : "vandaag";
    // A stream Habiwise does not recognise may be collected at the door, dropped off or on appointment:
    // the calendar only says it is listed, so the card does not tell anyone to put anything out.
    // Textile is neutral too until home collection is confirmed.
    if ((p.kinds || []).some(function (k) { return k === "other" || k === "textile"; })) {
      return {
        title: cap(list(p.names)),
        detail: "Staat " + when + " in de afvalkalender" + staleNote + ".",
        why: "In de afvalkalender van HVC staat " + wasteDate(p.date) + ": " + list(p.names) + ". Habiwise weet niet zeker of deze soort aan huis wordt opgehaald of weggebracht, of op afspraak, dus er staat niet bij dat je iets buiten moet zetten.",
      };
    }
    return {
      title: cap(list(p.names)) + " buiten zetten",
      detail: (many ? "Worden " : "Wordt ") + when + " opgehaald" + staleNote + ".",
      why: "In de afvalkalender van HVC staat " + wasteDate(p.date) + ": " + list(p.names) + ". HVC publiceert de dag, niet het tijdstip van ophalen." +
        (p.staleDays ? " Het schema is " + p.staleDays + " dagen geleden opgehaald; verschuivingen sindsdien zie je hier niet." : ""),
    };
  }
  // One short phrase for the quiet flag on Thuis when the calendar cannot be relied on.
  var WASTE_REASON = {
    unreachable: "De afvalkalender is niet op te halen. HVC reageert niet.",
    expired: "De opgeslagen afvalkalender is te oud om te tonen. Een datum kan zijn verschoven.",
    "home-changed": "De opgeslagen afvalkalender hoort bij een ander adres.",
    clock: "De klok staat vóór het tijdstip van de opgeslagen afvalkalender.",
  };
  // One line on what is wrong with the calendar, for the "Ophaaldagen onbekend" card.
  function wasteProblem(reason, coveredUntil) {
    if (reason === "schedule-ended") {
      var d = dateParts(coveredUntil);
      return "Het schema liep tot " + d.day + " " + d.month + ". Een nieuw schema is nog niet opgehaald.";
    }
    return WASTE_REASON[reason] || "De afvalkalender is niet beschikbaar.";
  }

  // ---- network health: what Thuis says about a lasting problem or a solved one ----
  var NETWORK_PROBLEM = {
    "internet-unreachable": function () { return { title: "Geen internet", detail: "Controleer de modem en de kabel." }; },
    "dns-failing": function () { return { title: "Websites worden niet gevonden", detail: "Internet werkt wel. Probeer de router opnieuw te starten." }; },
    "latency-high": function (n) { return { title: "Internet is traag", detail: n.latencyMs ? "Verbindingen starten na " + n.latencyMs + " ms." : "Verbindingen starten traag." }; },
    "connections-unstable": function (n) { return { title: "Het netwerk is onrustig", detail: (n.failurePct ? n.failurePct + "% van de verbindingen mislukt. " : "") + "Controleer wifi en kabels." }; },
  };
  var NETWORK_SOLVED = {
    "internet-unreachable": "Internet werkt weer",
    "dns-failing": "Websites worden weer gevonden",
    "latency-high": "Internet is weer snel",
    "connections-unstable": "Het netwerk is weer rustig",
  };
  function networkCard(n) {
    if (n.kind === "solved") return { title: NETWORK_SOLVED[n.key] || "Het netwerk is weer in orde", detail: "Opgelost rond " + n.since + "." };
    var f = NETWORK_PROBLEM[n.key];
    var text = f ? f(n) : { title: "Probleem met het netwerk", detail: "" };
    return { title: text.title, detail: text.detail, since: "Sinds ongeveer " + n.since, more: n.more ? "En nog " + n.more + (n.more === 1 ? " ander probleem" : " andere problemen") + "." : "" };
  }

  var NEWS_REASON = {
    default: "Het nieuws is nu niet beschikbaar. Er worden geen voorbeeldberichten getoond.",
    "not-configured": "Zet nieuws aan op je iPhone.",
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
    whole: whole,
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
    serviceText: SERVICE_TEXT,
    radarReason: RADAR_REASON,
    rain: rain,
    mobilityReason: MOBILITY_REASON,
    newsReason: NEWS_REASON,
    wasteReason: WASTE_REASON,
    wasteProblem: wasteProblem,
    networkCard: networkCard,
    wasteDay: wasteDay,
    wasteDate: wasteDate,
    scenes: SCENES,
    sceneName: function (id, dayPart) { return id === "morning" && dayPart ? DAY_PART[dayPart] || SCENES.morning : SCENES[id]; },
    driver: DRIVER,
  };
})((window.Habiwise = window.Habiwise || {}));
