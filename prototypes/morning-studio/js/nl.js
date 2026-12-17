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
  function deg(x) { return (x < 0 ? "−" : "") + one.format(Math.abs(x)) + "°"; }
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

  function headline(h) {
    var p = h.params;
    switch (h.kind) {
      case "traffic": return "Ongeval op de " + (p.road || "route") + ". Werk eerst even thuis.";
      case "frost": return "Vriezend koud, kans op gladheid. Neem de tijd.";
      case "rain": return p.dryFrom ? "Natte start, vanaf " + p.dryFrom + " wordt het droog." : "Een natte dag. Houd een jas bij de hand.";
      case "waste": return "Vandaag wordt de " + p.label + " opgehaald.";
      case "weekend": return "Fijn weekend. Helder weer en geen haast.";
      case "home": return "Thuiswerkdag. Rond de middag is stroom goedkoop.";
      default: return (CONDITION[p.condition] || "Rustig") + " en droog, later tot " + deg(p.maxC) + ".";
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
          why: "Er wordt tot " + decimal(p.maxMm) + " mm per uur verwacht, met een kans van minstens 50%.",
        };
      case "raincoat":
        return {
          title: "Regenjas in plaats van paraplu",
          detail: "Buien tot " + p.until + ", windkracht " + p.windBft + ".",
          why: "Bij windkracht " + p.windBft + " waait een paraplu snel om. Tot " + decimal(p.maxMm) + " mm per uur verwacht.",
        };
      case "frost":
        return {
          title: p.slipperyRisk === "high" ? "Kans op gladheid" : "Vorst vannacht",
          detail: (p.surfaceTemperatureC !== null ? "Wegdek " + deg(p.surfaceTemperatureC) + ". " : "Minimaal " + deg(p.minC) + ". ") +
            (p.scrapeMinutes ? "Reken " + p.scrapeMinutes + " min extra voor ijskrabben." : "Pas op op de fiets."),
          why: "Een wegdek onder nul maakt vooral niet-gestrooide wegen en fietspaden glad. De temperatuur komt vandaag nauwelijks boven nul.",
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
          detail: "Dan ben je " + p.minutes + " min onderweg, " + p.savedMinutes + " min sneller dan nu.",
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
          detail: "Klaar om " + p.finishAt + (p.beforeDinner ? ", ruim voor het eten" : "") + ". Bespaart " + money(p.savingsEur) + ".",
          why: "Dit is het goedkoopste moment van vandaag waarop hij voor " + p.readyBefore + " klaar is. Op basis van de gepubliceerde tarieven van vandaag. Gebruik de uitgestelde start.",
        };
      case "dishwasher-anytime":
        return {
          title: "Vaatwasser: start wanneer het uitkomt",
          detail: "Klaar vóór " + p.readyBefore + ". Wachten scheelt minder dan " + money(0.05) + ".",
          why: "De gepubliceerde tarieven van vandaag liggen dicht bij elkaar.",
        };
      case "washer-postpone":
        return {
          title: "Was kan tot morgen wachten",
          detail: "Naar verwachting ongeveer " + money(p.benefitEur) + " voordeliger.",
          why: "Morgen wordt " + (DRIVER[p.driver] || "ander weer") + " verwacht, wat stroom meestal goedkoper maakt. De tarieven van morgen zijn nog niet bekend: ze verschijnen rond 13:00. Dit is een verwachting, geen vaststaand tarief.",
        };
      case "washer-today":
        return {
          title: "Wasmachine vandaag om " + p.startAt,
          detail: "Klaar om " + p.finishAt + ". Wachten op morgen loont nauwelijks.",
          why: "Uitstellen tot morgen levert naar verwachting hooguit " + money(p.benefitEur || 0) + " op. Dat is te weinig om de was te laten liggen. De tarieven van morgen zijn nog niet gepubliceerd.",
        };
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
  };

  function eventCopy(e) {
    var delay = e.delayMinutes ? "+" + e.delayMinutes + " min · " : "";
    switch (e.kind) {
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
    "missing-coordinates": "Stel coördinaten in of los je adres op om zonnetijden te berekenen.",
    "missing-home": "Er is geen woning geconfigureerd.",
    "missing-snapshot": "Er is nog geen lokale momentopname gemaakt.",
    planned: "Komt in een volgende versie.",
  };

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
    greeting: greeting,
    headline: headline,
    advice: advice,
    condition: function (c) { return CONDITION[c] || c; },
    development: function (d) { return DEVELOPMENT[d] || d; },
    certainty: CERTAINTY,
    event: EVENT,
    eventCopy: eventCopy,
    provenance: PROVENANCE,
    unavailableReason: UNAVAILABLE_REASON,
    scenes: SCENES,
    driver: DRIVER,
  };
})((window.Habiwise = window.Habiwise || {}));
