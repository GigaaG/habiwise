/*
 * Simulated demonstration inputs for the Morning Studio.
 *
 * Everything in this file is fictional. Weather, traffic, tariffs, waste dates
 * and news are invented for demonstration. Solar times were calculated offline
 * with habiwise.solar_geometry for a generic location in the Schagen area, not
 * for a real household. Times are local (Europe/Amsterdam).
 */
(function (H) {
  "use strict";

  // Expand compact hourly series that start at 06:00.
  function hourly(temps, feels, conditions, mm, probability) {
    return temps.map(function (t, i) {
      return {
        hour: 6 + i,
        temperatureC: t,
        feelsLikeC: feels[i],
        condition: conditions[i],
        precipitationMm: mm[i],
        precipitationProbability: probability[i],
      };
    });
  }

  function repeat(value, n) {
    return Array.from({ length: n }, function () { return value; });
  }

  // Winter day-ahead tariffs in EUR/kWh, all-in, for the local hours 00..23.
  var WINTER = [0.24, 0.23, 0.22, 0.22, 0.22, 0.23, 0.27, 0.33, 0.36, 0.32, 0.28, 0.26,
    0.24, 0.23, 0.25, 0.29, 0.34, 0.39, 0.41, 0.37, 0.32, 0.29, 0.27, 0.25];

  // Simplified route geometry as [longitude, latitude] points. Hand-drawn for
  // the demonstration map: approximate, not survey data and not a routing result.
  var PATH = {
    n242: [[4.800, 52.787], [4.796, 52.745], [4.789, 52.700], [4.772, 52.662], [4.760, 52.640]],
    a9: [[4.760, 52.640], [4.735, 52.610], [4.712, 52.566], [4.700, 52.525], [4.674, 52.490], [4.661, 52.465], [4.668, 52.422], [4.698, 52.384], [4.735, 52.350]],
    a5: [[4.735, 52.350], [4.716, 52.326], [4.700, 52.306]],
    a9north: [[4.760, 52.640], [4.735, 52.610], [4.712, 52.566], [4.700, 52.525]],
    n203: [[4.700, 52.525], [4.738, 52.507], [4.766, 52.499], [4.800, 52.470], [4.828, 52.446]],
    n245: [[4.800, 52.787], [4.868, 52.760], [4.958, 52.704], [5.018, 52.657]],
    a7: [[5.018, 52.657], [5.001, 52.600], [4.976, 52.541], [4.954, 52.505], [4.900, 52.470], [4.846, 52.446]],
    a8: [[4.828, 52.446], [4.860, 52.425], [4.890, 52.410]],
    a10: [[4.890, 52.410], [4.862, 52.386], [4.842, 52.365], [4.830, 52.345], [4.790, 52.330], [4.740, 52.316], [4.700, 52.306]],
  };

  var ROUTE_NORMAL = [
    { road: "N242", from: "Schagen", to: "Alkmaar", normalMinutes: 14, path: PATH.n242 },
    { road: "A9", from: "Alkmaar", to: "Knp. Raasdorp", normalMinutes: 18, path: PATH.a9 },
    { road: "A5", from: "Knp. Raasdorp", to: "Werk", normalMinutes: 6, path: PATH.a5 },
  ];

  function route(minutes, status) {
    return ROUTE_NORMAL.map(function (segment, i) {
      return Object.assign({}, segment, { minutes: minutes[i], status: status[i] });
    });
  }

  // Two simulated alternatives; minutes are given per scenario.
  function alternatives(viaZaandam, viaA7) {
    return [
      {
        id: "via-n203", name: "Via N203 en A8", minutes: viaZaandam,
        segments: [
          { road: "N242", path: PATH.n242 }, { road: "A9", path: PATH.a9north }, { road: "N203", path: PATH.n203 },
          { road: "A8", path: PATH.a8 }, { road: "A10", path: PATH.a10 },
        ],
      },
      {
        id: "via-a7", name: "Via N245, A7 en A8", minutes: viaA7,
        segments: [{ road: "N245", path: PATH.n245 }, { road: "A7", path: PATH.a7 }, { road: "A8", path: PATH.a8 }, { road: "A10", path: PATH.a10 }],
      },
    ];
  }

  var NEWS = {
    national: [
      { id: "n1", art: "traffic", category: "Verkeer", title: "Proef met slimme verkeerslichten wordt landelijk uitgebreid", summary: "Kruispunten die zich aanpassen aan fietsers en bussen worden in meer gemeenten getest. De eerste resultaten laten kortere wachttijden zien.", minutesAgo: 38 },
      { id: "n2", art: "winter", category: "Klimaat", title: "December tot nu toe zacht en nat, maar de vorst komt eraan", summary: "Na weken van milde temperaturen verwachten meteorologen een koudere periode. Op de wegen kan het 's ochtends glad zijn.", minutesAgo: 72 },
      { id: "n3", art: "energy-home", category: "Wonen", title: "Steeds meer huishoudens verschuiven verbruik naar goedkope uren", summary: "Met dynamische tarieven draaien gezinnen vaker de vaatwasser en wasmachine wanneer stroom goedkoop is.", minutesAgo: 115 },
    ],
    regional: [
      { id: "r1", art: "ice-rink", category: "Schagen", title: "Ijsbaan op de Markt opent vrijdagavond", summary: "Vrijwilligers bouwden de baan in drie dagen. De opening begint om 19:00 met muziek en warme chocolademelk.", minutesAgo: 25 },
      { id: "r2", art: "market", category: "Tuitjenhorn", title: "Dorpshuis zoekt vrijwilligers voor de kerstmarkt", summary: "Voor de markt op zaterdag zijn nog handen nodig bij de opbouw en de koffiekraam.", minutesAgo: 140 },
      { id: "r3", art: "recycling", category: "Warmenhuizen", title: "Proef met inzamelen van frituurvet aan huis", summary: "Bewoners kunnen gebruikt frituurvet in een speciale fles meegeven met de reguliere inzameling.", minutesAgo: 205 },
    ],
    local: [
      { id: "l1", art: "roadworks", category: "Wegwerkzaamheden", title: "Werk aan de N242 bij Schagen-Oost tot eind januari", summary: "In de avonduren is één rijstrook afgesloten. Overdag zijn er geen beperkingen verwacht.", minutesAgo: 300 },
      { id: "l2", art: "charging", category: "Energie", title: "Gemeente plaatst extra laadpalen in drie wijken", summary: "De nieuwe palen komen er volgend voorjaar. Bewoners kunnen tot eind januari locaties voorstellen.", minutesAgo: 420 },
    ],
  };

  var AUDIO = {
    playlists: [
      { id: "calm", title: "Rustig wakker", mood: "Zachte piano en ambient", minutes: 48 },
      { id: "acoustic", title: "Akoestische ochtend", mood: "Gitaar en warme stemmen", minutes: 62 },
      { id: "focus", title: "Koffie en focus", mood: "Lo-fi zonder tekst", minutes: 75 },
    ],
    selected: "calm",
    playing: false,
    volume: 28,
    ramp: { enabled: true, fromVolume: 10, toVolume: 32, minutes: 15 },
  };

  var DISHWASHER = { energyKwh: 1.05, durationMinutes: 165, readyBefore: "18:00" };
  var WASHER = { energyKwh: 1.4, durationMinutes: 120, latestFinish: "22:00", pending: true };

  var scenarios = [
    {
      id: "workday",
      label: "Normale werkdag",
      description: "Grijs en droog, normaal verkeer",
      date: "2026-12-15", time: "07:10", utcOffset: "+01:00",
      dayType: "workday", workLocation: "office",
      calendar: { firstCommitment: "09:30" },
      solar: { sunrise: "08:46", sunset: "16:25", daylightSeconds: 27507, daylightChangeSeconds: -48 },
      weather: {
        condition: "cloudy", temperatureC: 6, feelsLikeC: 3, windBft: 3, windDirection: "ZW", humidity: 86,
        minC: 5, maxC: 8,
        hourly: hourly(
          [5, 6, 6, 6, 7, 7, 8, 8, 8, 8, 7, 7, 6, 6, 6, 5],
          [2, 3, 3, 4, 4, 5, 6, 6, 6, 5, 4, 4, 3, 3, 3, 2],
          ["cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "partly-cloudy", "partly-cloudy", "partly-cloudy", "partly-cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy"],
          repeat(0, 16), [10, 10, 15, 15, 10, 10, 5, 5, 5, 10, 15, 20, 20, 25, 25, 20]),
        nowcast: repeat(0, 24),
        developments: [{ at: "11:00", kind: "sunny-spells" }, { at: "16:00", kind: "clouding-over" }],
      },
      road: null,
      traffic: {
        route: route([15, 20, 6], ["free", "busy", "free"]),
        alternatives: alternatives(47, 48),
        events: [{ kind: "congestion", road: "A9", location: "Heiloo – Uitgeest", delayMinutes: 3 }],
        departures: [{ at: "07:15", minutes: 41 }, { at: "07:45", minutes: 47 }, { at: "08:15", minutes: 44 }],
      },
      energy: {
        today: WINTER,
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.22, driver: "similar" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "traffic",
      label: "Zware verkeershinder",
      description: "Ongeval op de A9 en extra drukte",
      date: "2026-12-16", time: "07:05", utcOffset: "+01:00",
      dayType: "workday", workLocation: "office",
      calendar: { firstCommitment: "10:30" },
      solar: { sunrise: "08:47", sunset: "16:25", daylightSeconds: 27467, daylightChangeSeconds: -40 },
      weather: {
        condition: "cloudy", temperatureC: 5, feelsLikeC: 2, windBft: 4, windDirection: "W", humidity: 90,
        minC: 4, maxC: 7,
        hourly: hourly(
          [4, 5, 5, 5, 6, 6, 7, 7, 7, 7, 6, 6, 5, 5, 5, 4],
          [1, 2, 2, 2, 3, 3, 4, 4, 4, 4, 3, 3, 2, 2, 2, 1],
          ["cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "partly-cloudy", "partly-cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy"],
          repeat(0, 16), [15, 15, 20, 20, 15, 15, 10, 10, 10, 15, 20, 20, 25, 25, 20, 20]),
        nowcast: repeat(0, 24),
        developments: [{ at: "13:00", kind: "sunny-spells" }],
      },
      road: null,
      traffic: {
        route: route([16, 62, 9], ["busy", "jam", "busy"]),
        alternatives: alternatives(58, 63),
        events: [
          { kind: "incident", road: "A9", location: "Knp. Velsen – Knp. Raasdorp", delayMinutes: 38, detail: "Ongeval met twee auto's, linkerrijstrook dicht" },
          { kind: "roadworks", road: "N242", location: "Schagen-Oost", delayMinutes: 2, detail: "Rijstrookversmalling tot eind januari" },
          { kind: "congestion", road: "A5", location: "Knp. Raasdorp – Hoofddorp", delayMinutes: 3 },
          { kind: "suspected", road: "A9", location: "Alkmaar – Uitgeest", delayMinutes: null, detail: "Mogelijk drukker door omrijdend verkeer" },
        ],
        departures: [{ at: "07:15", minutes: 87 }, { at: "08:00", minutes: 74 }, { at: "08:45", minutes: 52 }, { at: "09:15", minutes: 44 }],
      },
      energy: {
        today: WINTER,
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.21, driver: "similar" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "cold",
      label: "Koude winterochtend",
      description: "Strenge vorst en kans op gladheid",
      date: "2027-01-14", time: "07:15", utcOffset: "+01:00",
      dayType: "workday", workLocation: "office",
      calendar: { firstCommitment: "09:00" },
      solar: { sunrise: "08:46", sunset: "16:53", daylightSeconds: 29203, daylightChangeSeconds: 145 },
      weather: {
        condition: "clear", temperatureC: -4, feelsLikeC: -9, windBft: 3, windDirection: "NO", humidity: 82,
        minC: -6, maxC: 1,
        hourly: hourly(
          [-5, -5, -4, -4, -3, -2, -1, 0, 1, 1, 0, -1, -2, -3, -3, -4],
          [-10, -10, -9, -9, -8, -6, -5, -4, -3, -3, -4, -5, -7, -8, -8, -9],
          ["clear", "clear", "clear", "clear", "clear", "clear", "clear", "clear", "partly-cloudy", "partly-cloudy", "clear", "clear", "clear", "clear", "clear", "clear"],
          repeat(0, 16), repeat(0, 16)),
        nowcast: repeat(0, 24),
        developments: [{ at: "12:00", kind: "above-freezing" }, { at: "17:00", kind: "freezing-again" }],
      },
      road: {
        surfaceTemperatureC: -2.5,
        slipperyRisk: "high",
        gritting: [{ roads: "A9 en A5", at: "04:30" }, { roads: "N242", at: "05:10" }],
        ungritted: "Lokale wegen en fietspaden",
      },
      traffic: {
        route: route([17, 23, 7], ["busy", "busy", "free"]),
        alternatives: alternatives(53, 55),
        events: [
          { kind: "congestion", road: "A9", location: "Alkmaar – Heiloo", delayMinutes: 5 },
          { kind: "suspected", road: "N242", location: "Rotonde Schagen-Oost", delayMinutes: null, detail: "Mogelijk drukker door voorzichtig rijden bij gladheid" },
        ],
        departures: [{ at: "07:15", minutes: 47 }, { at: "07:45", minutes: 52 }],
      },
      energy: {
        today: [0.28, 0.27, 0.27, 0.27, 0.28, 0.30, 0.35, 0.42, 0.46, 0.40, 0.35, 0.33,
          0.31, 0.30, 0.32, 0.36, 0.42, 0.47, 0.48, 0.44, 0.38, 0.34, 0.31, 0.29],
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.27, driver: "cold" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "rain",
      label: "Regenachtige ochtend",
      description: "Buien tot halverwege de ochtend",
      date: "2026-11-20", time: "07:20", utcOffset: "+01:00",
      dayType: "workday", workLocation: "office",
      calendar: { firstCommitment: "09:30" },
      solar: { sunrise: "08:12", sunset: "16:39", daylightSeconds: 30454, daylightChangeSeconds: -179 },
      weather: {
        condition: "heavy-rain", temperatureC: 9, feelsLikeC: 5, windBft: 6, windDirection: "ZW", humidity: 95,
        minC: 8, maxC: 11,
        hourly: hourly(
          [9, 9, 9, 9, 10, 10, 11, 11, 11, 10, 10, 10, 9, 9, 9, 9],
          [5, 5, 5, 6, 7, 7, 8, 8, 8, 7, 7, 7, 6, 6, 6, 6],
          ["rain", "heavy-rain", "heavy-rain", "rain", "cloudy", "cloudy", "partly-cloudy", "partly-cloudy", "partly-cloudy", "cloudy", "cloudy", "rain", "rain", "cloudy", "cloudy", "cloudy"],
          [1.2, 3.4, 2.8, 0.9, 0.1, 0, 0, 0, 0, 0.1, 0.2, 0.8, 0.6, 0.1, 0, 0],
          [90, 95, 95, 80, 40, 25, 15, 10, 10, 25, 40, 65, 60, 30, 20, 15]),
        nowcast: [3.6, 4.1, 4.8, 5.2, 4.4, 3.9, 3.1, 2.8, 2.4, 2.9, 3.3, 2.6, 2.0, 1.6, 1.2, 0.9, 0.6, 0.4, 0.2, 0.1, 0, 0, 0, 0],
        developments: [{ at: "09:30", kind: "rain-ends" }, { at: "17:00", kind: "showers-return" }],
      },
      road: null,
      traffic: {
        route: route([17, 27, 7], ["busy", "busy", "busy"]),
        alternatives: alternatives(56, 55),
        events: [
          { kind: "congestion", road: "A9", location: "Heiloo – Knp. Velsen", delayMinutes: 7 },
          { kind: "suspected", road: "A9", location: "Hele traject", delayMinutes: null, detail: "Mogelijk drukker door regen en slecht zicht" },
        ],
        departures: [{ at: "07:30", minutes: 51 }, { at: "08:00", minutes: 56 }, { at: "08:30", minutes: 47 }],
      },
      energy: {
        today: WINTER,
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.20, driver: "wind" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "home",
      label: "Thuiswerkdag",
      description: "Geen reis, wel goedkope stroom rond de middag",
      date: "2026-12-14", time: "07:30", utcOffset: "+01:00",
      dayType: "workday", workLocation: "home",
      calendar: { firstCommitment: "09:00" },
      solar: { sunrise: "08:45", sunset: "16:25", daylightSeconds: 27555, daylightChangeSeconds: -54 },
      weather: {
        condition: "partly-cloudy", temperatureC: 4, feelsLikeC: 1, windBft: 2, windDirection: "Z", humidity: 84,
        minC: 3, maxC: 8,
        hourly: hourly(
          [3, 3, 4, 4, 5, 6, 7, 8, 8, 7, 6, 5, 5, 4, 4, 4],
          [0, 0, 1, 1, 3, 4, 5, 6, 6, 5, 4, 3, 2, 2, 1, 1],
          ["partly-cloudy", "partly-cloudy", "partly-cloudy", "partly-cloudy", "clear", "clear", "clear", "clear", "partly-cloudy", "partly-cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy"],
          repeat(0, 16), [5, 5, 5, 5, 5, 5, 5, 5, 10, 10, 15, 20, 20, 20, 20, 15]),
        nowcast: repeat(0, 24),
        developments: [{ at: "10:00", kind: "sunny" }, { at: "15:00", kind: "clouding-over" }],
      },
      road: null,
      traffic: null,
      energy: {
        today: [0.24, 0.23, 0.22, 0.22, 0.22, 0.23, 0.27, 0.32, 0.30, 0.24, 0.18, 0.15,
          0.13, 0.14, 0.19, 0.27, 0.34, 0.39, 0.41, 0.37, 0.32, 0.29, 0.27, 0.25],
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.21, driver: "cloud" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "weekend",
      label: "Ontspannen weekend",
      description: "Zonnige zaterdag, morgen goedkope stroom",
      date: "2026-12-19", time: "09:20", utcOffset: "+01:00",
      dayType: "weekend", workLocation: null,
      calendar: null,
      solar: { sunrise: "08:49", sunset: "16:26", daylightSeconds: 27386, daylightChangeSeconds: -20 },
      weather: {
        condition: "clear", temperatureC: 5, feelsLikeC: 3, windBft: 2, windDirection: "O", humidity: 78,
        minC: 1, maxC: 7,
        hourly: hourly(
          [1, 2, 2, 3, 5, 6, 7, 7, 7, 6, 5, 4, 3, 3, 2, 2],
          [-1, 0, 0, 1, 3, 4, 5, 6, 6, 5, 3, 2, 1, 1, 0, 0],
          ["clear", "clear", "clear", "clear", "clear", "clear", "clear", "partly-cloudy", "partly-cloudy", "partly-cloudy", "clear", "clear", "clear", "clear", "clear", "clear"],
          repeat(0, 16), repeat(5, 16)),
        nowcast: repeat(0, 24),
        developments: [{ at: "16:26", kind: "sunset-clear" }],
      },
      road: null,
      traffic: null,
      energy: {
        today: [0.25, 0.24, 0.23, 0.23, 0.23, 0.24, 0.25, 0.27, 0.28, 0.27, 0.25, 0.23,
          0.22, 0.22, 0.24, 0.28, 0.33, 0.37, 0.38, 0.35, 0.31, 0.28, 0.26, 0.25],
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.04, driver: "wind" },
      },
      waste: [],
      news: NEWS,
    },
    {
      id: "waste",
      label: "Afvalophaaldag",
      description: "GFT-container moet vanochtend buiten",
      date: "2026-12-22", time: "06:55", utcOffset: "+01:00",
      dayType: "workday", workLocation: "office",
      calendar: { firstCommitment: "09:00" },
      solar: { sunrise: "08:51", sunset: "16:27", daylightSeconds: 27368, daylightChangeSeconds: 1 },
      weather: {
        condition: "cloudy", temperatureC: 3, feelsLikeC: 0, windBft: 3, windDirection: "N", humidity: 88,
        minC: 2, maxC: 6,
        hourly: hourly(
          [3, 3, 3, 3, 4, 5, 5, 6, 6, 5, 5, 4, 4, 3, 3, 3],
          [0, 0, 0, 0, 1, 2, 2, 3, 3, 2, 2, 1, 1, 0, 0, 0],
          ["cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "partly-cloudy", "partly-cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy", "cloudy"],
          repeat(0, 16), [15, 15, 15, 15, 15, 10, 10, 10, 15, 15, 20, 20, 20, 20, 20, 20]),
        nowcast: repeat(0, 24),
        developments: [{ at: "12:00", kind: "sunny-spells" }],
      },
      road: null,
      traffic: {
        route: route([14, 19, 6], ["free", "free", "free"]),
        alternatives: alternatives(45, 47),
        events: [],
        departures: [{ at: "07:15", minutes: 39 }, { at: "07:45", minutes: 45 }],
      },
      energy: {
        today: WINTER,
        tomorrow: { status: "estimated", cheapestBlockEurPerKwh: 0.22, driver: "similar" },
      },
      waste: [{ stream: "gft", label: "GFT", container: "groene container", collectionDate: "2026-12-22", outBy: "07:30" }],
      news: NEWS,
    },
  ];

  scenarios.forEach(function (s) {
    s.appliances = { dishwasher: DISHWASHER, washer: WASHER };
    s.audio = AUDIO;
  });

  H.scenarios = scenarios;
})((window.Habiwise = window.Habiwise || {}));
