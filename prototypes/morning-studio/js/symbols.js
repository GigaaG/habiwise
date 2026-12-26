/*
 * Semantic symbols. Each entry names the SF Symbol a native tvOS client would
 * use and carries an original line drawing for the browser prototype.
 *
 * The SVG paths are drawn for Habiwise and fall under the repository license.
 * No Apple symbol artwork is included or redistributed. Verify SF Symbol names
 * and availability in the SF Symbols app before native use.
 */
(function (H) {
  "use strict";

  var CLOUD = "M9 24h14a5.5 5.5 0 0 0 .6-11A7.5 7.5 0 0 0 9.3 14.6 4.8 4.8 0 0 0 9 24z";
  var SMALL_CLOUD = "M9 20h13a4.5 4.5 0 0 0 .5-9A6.5 6.5 0 0 0 10 12.4 4 4 0 0 0 9 20z";

  var symbols = {
    sun: { sf: "sun.max.fill", svg: '<circle cx="16" cy="16" r="5.5"/><path d="M16 4v3M16 25v3M4 16h3M25 16h3M7.5 7.5l2.1 2.1M22.4 22.4l2.1 2.1M7.5 24.5l2.1-2.1M22.4 9.6l2.1-2.1"/>' },
    moon: { sf: "moon.stars.fill", svg: '<path d="M21 21.5A9 9 0 0 1 13 7a9.5 9.5 0 1 0 11.5 12 8.8 8.8 0 0 1-3.5 2.5z"/><path d="M23 6v4M21 8h4"/>' },
    "partly-cloudy": { sf: "cloud.sun.fill", svg: '<path d="M12 5v2M5.5 11.5H7M7.3 6.8l1.2 1.2M17 7.2l-1.1 1.1"/><path d="M8.6 14.2A4.5 4.5 0 0 1 16 9.6"/><path d="M11 26h12a5 5 0 0 0 .5-10A6.8 6.8 0 0 0 11.2 17.5 4.3 4.3 0 0 0 11 26z"/>' },
    cloudy: { sf: "cloud.fill", svg: '<path d="' + CLOUD + '"/>' },
    rain: { sf: "cloud.rain.fill", svg: '<path d="' + SMALL_CLOUD + '"/><path d="M11 24l-1.5 3.5M16 24l-1.5 3.5M21 24l-1.5 3.5"/>' },
    "heavy-rain": { sf: "cloud.heavyrain.fill", svg: '<path d="' + SMALL_CLOUD + '"/><path d="M10 23l-2 5M14.5 23l-2 5M19 23l-2 5M23.5 23l-2 5"/>' },
    "clear-night": { sf: "moon.stars.fill", svg: null, alias: "moon" },
    fog: { sf: "cloud.fog.fill", svg: '<path d="M6 13h20M4 18h24M7 23h18"/>' },
    frost: { sf: "thermometer.snowflake", svg: '<path d="M11 5a3 3 0 0 1 6 0v12.5a5.5 5.5 0 1 1-6 0z"/><path d="M14 13v8"/><path d="M24 6v10M20 8.5l8 5M28 8.5l-8 5"/>' },
    snow: { sf: "snowflake", svg: '<path d="M16 4v24M5.6 10l20.8 12M5.6 22l20.8-12M13 6l3 3 3-3M13 26l3-3 3 3"/>' },
    wind: { sf: "wind", svg: '<path d="M4 12h15a3.5 3.5 0 1 0-3.5-3.5M4 17h20a3.5 3.5 0 1 1-3.5 3.5M4 22h9"/>' },
    umbrella: { sf: "umbrella.fill", svg: '<path d="M4 16a12 12 0 0 1 24 0z"/><path d="M16 16v9a3 3 0 0 1-6 0"/><path d="M16 4v0"/>' },
    raincoat: { sf: "cloud.rain.fill", svg: null, alias: "rain" },
    "rain-ends": { sf: "cloud.sun.rain.fill", svg: '<path d="M20 4v2M26 10h-1.5M24.5 5.5l-1 1"/><path d="M15.8 9.2A4.5 4.5 0 0 1 22.6 13"/><path d="M7 21h12a4.3 4.3 0 0 0 .4-8.6A6 6 0 0 0 7.8 13.6 3.8 3.8 0 0 0 7 21z"/><path d="M10 25l-1 2.5M15 25l-1 2.5"/>' },
    jacket: { sf: "tshirt.fill", svg: '<path d="M12 4l4 4 4-4 6 3 3 7-4 2-2-3v15H9V13l-2 3-4-2 3-7z"/><path d="M16 8v19"/>' },
    walk: { sf: "figure.walk", svg: '<circle cx="17" cy="5.5" r="2.5"/><path d="M15 11l-4 4v5M15 11l4 3h4M15 11l-1 8 4 4v5M14 19l-4 9"/>' },
    sunrise: { sf: "sunrise.fill", svg: '<path d="M4 23h24M8.5 23a7.5 7.5 0 0 1 15 0"/><path d="M16 4v8M12.5 8.5 16 5l3.5 3.5M5.5 16.5l1.8 1M26.5 16.5l-1.8 1"/><path d="M9 27h14"/>' },
    sunset: { sf: "sunset.fill", svg: '<path d="M4 23h24M8.5 23a7.5 7.5 0 0 1 15 0"/><path d="M16 4v8M12.5 8.5 16 12l3.5-3.5M5.5 16.5l1.8 1M26.5 16.5l-1.8 1"/><path d="M9 27h14"/>' },
    daylight: { sf: "sun.horizon.fill", svg: '<path d="M4 21h24M9 21a7 7 0 0 1 14 0"/><path d="M16 7v3M7.5 11.5l2 2M24.5 11.5l-2 2M3.5 16.5h2.5M26 16.5h2.5"/><path d="M8 25h16"/>' },
    car: { sf: "car.fill", svg: '<path d="M5 20l2.5-7.5A3 3 0 0 1 10.3 10.5h11.4a3 3 0 0 1 2.8 2L27 20v5h-3v-2H8v2H5z"/><path d="M5 20h22"/><circle cx="10" cy="20" r="0.6"/><circle cx="22" cy="20" r="0.6"/>' },
    alternative: { sf: "arrow.triangle.branch", svg: '<path d="M10 28V14a6 6 0 0 1 6-6h8M20 4l4 4-4 4"/><path d="M10 16c0-4 6-4 6-9"/>' },
    incident: { sf: "exclamationmark.triangle.fill", svg: '<path d="M16 4 29 27H3z"/><path d="M16 12v7M16 23v.5"/>' },
    reported: { sf: "exclamationmark.triangle.fill", svg: '<path d="M16 4 29 27H3z"/><path d="M16 12v7M16 23v.5"/>' },
    roadworks: { sf: "cone.fill", svg: '<path d="M13 5h6l6 20H7z"/><path d="M10.5 13h11M9 19h14M4 27h24"/>' },
    congestion: { sf: "car.2.fill", svg: '<path d="M3 17l2-5a2.5 2.5 0 0 1 2.3-1.5h6.4a2.5 2.5 0 0 1 2.3 1.5l2 5v4H3z"/><path d="M14 20l2-5a2.5 2.5 0 0 1 2.3-1.5h6.4a2.5 2.5 0 0 1 2.3 1.5l2 5v4H14z"/>' },
    suspected: { sf: "car.2.fill", svg: null, alias: "congestion" },
    road: { sf: "road.lanes", svg: '<path d="M11 4 6 28M21 4l5 24M16 5v3M16 12v3M16 19v3M16 26v2"/>' },
    "home-office": { sf: "house.fill", svg: '<path d="M4 15 16 5l12 10"/><path d="M7 13v14h18V13"/><path d="M13 27v-7h6v7"/>' },
    clock: { sf: "clock.fill", svg: '<circle cx="16" cy="16" r="12"/><path d="M16 9v7l5 3"/>' },
    dishwasher: { sf: "dishwasher.fill", svg: '<rect x="6" y="4" width="20" height="24" rx="3"/><path d="M6 10h20M10 7h.5M14 7h.5"/><circle cx="16" cy="19" r="5"/><path d="M13.5 19a2.5 2.5 0 0 1 2.5-2.5"/>' },
    washer: { sf: "washer.fill", svg: '<rect x="6" y="4" width="20" height="24" rx="3"/><path d="M6 10h20M10 7h.5M21 7h2"/><circle cx="16" cy="19" r="5.5"/><path d="M11 19c2 1.5 4 -1.5 6 0s3.5 1 5 0"/>' },
    dryer: { sf: "dryer.fill", svg: '<rect x="6" y="4" width="20" height="24" rx="3"/><path d="M6 10h20M10 7h.5M21 7h2"/><circle cx="16" cy="19" r="5.5"/><path d="M13 17.5c1-1 2 1 3 0s2 1 3 0M13 20.5c1-1 2 1 3 0s2 1 3 0"/>' },
    "robot-vacuum": { sf: "robotic.vacuum.fill", svg: '<circle cx="16" cy="16" r="11"/><circle cx="16" cy="16" r="3.5"/><path d="M8 9.5a11 11 0 0 1 5-3M25 22l-3 3"/>' },
    waste: { sf: "trash.fill", svg: '<path d="M5 8h22M12 8V5h8v3M8 8l1.5 19h13L24 8"/><path d="M13 13v9M19 13v9"/>' },
    "waste-gft": { sf: "leaf.fill", svg: '<path d="M16 9.500C13 5.500 7 7 7 13c0 6 3 12.500 6 14 1.500.7 2.500-.5 3-.5s1.500 1.200 3 .5c3-1.500 6-8 6-14 0-6-6-7.500-9-3.500z"/><path d="M16 9.500C16 6.500 17 4.500 20 3.500"/><path d="M12.500 17.500c0 1.500.7 2.500 1.500 3"/>' },
    "waste-paper": { sf: "shippingbox.fill", svg: '<path d="M6.500 12.500v13a1.500 1.500 0 0 0 1.500 1.500h16a1.500 1.500 0 0 0 1.500-1.500v-13"/><path d="M6.500 12.500 10 6.500h12l3.500 6M6.500 12.500h19M16 6.500v6M12.500 20h7"/>' },
    "waste-packaging": { sf: "waterbottle.fill", svg: '<path d="M8 4h5M9 4v4.500l-3 4V26a1.500 1.500 0 0 0 1.500 1.500H12A1.500 1.500 0 0 0 13.500 26V12.500l-3-4V4M6 18h7.500"/><path d="M17 12.500 20.500 7l3.500 5.500v13.500a1.500 1.500 0 0 1-1.500 1.500h-4A1.500 1.500 0 0 1 17 26zM17 12.500h7"/>' },
    "waste-rest": { sf: "bag.fill", svg: '<path d="M12.500 11C9 13.500 6.500 17 6.500 21c0 3.700 3.500 6.500 9.500 6.500s9.500-2.800 9.500-6.500c0-4-2.500-7.500-6-10"/><path d="M12.500 11h7M16 11 12.500 5c2 0 3.500 2 3.500 6zM16 11l3.500-6c-2 0-3.500 2-3.500 6z"/>' },
    "waste-other": { sf: "trash.fill", svg: null, alias: "waste" },
    alert: { sf: "exclamationmark.triangle.fill", svg: '<path d="M16 5 28 26H4z"/><path d="M16 13v6M16 22.5v.5"/>' },
    bolt: { sf: "bolt.fill", svg: '<path d="M18 3 7 18h8l-2 11 11-15h-8z"/>' },
    newspaper: { sf: "newspaper.fill", svg: '<path d="M6 6h17v19a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2zM23 11h3v14a2 2 0 0 1-4 0"/><path d="M10 11h9M10 15h9M10 19h5"/>' },
    music: { sf: "music.note", svg: '<path d="M12 24V7l14-3v16"/><circle cx="8.5" cy="24" r="3.5"/><circle cx="22.5" cy="20" r="3.5"/>' },
    play: { sf: "play.fill", svg: '<path d="M10 6.5v19L25 16z" fill="currentColor"/>' },
    pause: { sf: "pause.fill", svg: '<path d="M10 7v18M22 7v18" stroke-width="4"/>' },
    "volume-down": { sf: "speaker.wave.1.fill", svg: '<path d="M5 12h5l7-6v20l-7-6H5z"/><path d="M21 12.5a5 5 0 0 1 0 7"/>' },
    "volume-up": { sf: "speaker.wave.3.fill", svg: '<path d="M4 12h5l7-6v20l-7-6H4z"/><path d="M20 12.5a5 5 0 0 1 0 7M23.5 9a10 10 0 0 1 0 14"/>' },
    info: { sf: "info.circle", svg: '<circle cx="16" cy="16" r="12"/><path d="M16 14v8M16 10v.5"/>' },
    sliders: { sf: "slider.horizontal.3", svg: '<path d="M5 9h13M24 9h3M5 16h4M15 16h12M5 23h15M26 23h1"/><circle cx="21" cy="9" r="2.5"/><circle cx="12" cy="16" r="2.5"/><circle cx="23" cy="23" r="2.5"/>' },
    check: { sf: "checkmark.circle.fill", svg: '<circle cx="16" cy="16" r="12"/><path d="M11 16.5l3.5 3.5 7-8"/>' },
    "traffic-light": { sf: "light.beacon.max", svg: '<rect x="11" y="3" width="10" height="22" rx="3"/><circle cx="16" cy="8.5" r="2"/><circle cx="16" cy="14" r="2"/><circle cx="16" cy="19.5" r="2"/><path d="M16 25v4"/>' },
    skate: { sf: "figure.skating", svg: '<circle cx="18" cy="5.5" r="2.5"/><path d="M17 10l-5 4 4 4-3 6M17 10l5 3M16 18l5 2"/><path d="M8 27h10M20 26h6"/>' },
    star: { sf: "star.fill", svg: '<path d="M16 4l3.6 7.6 8.2 1-6 5.7 1.6 8.2L16 22.4l-7.4 4.1 1.6-8.2-6-5.7 8.2-1z"/>' },
    plug: { sf: "powerplug.fill", svg: '<path d="M12 4v6M20 4v6M9 10h14v5a7 7 0 0 1-14 0zM16 22v6"/>' },
    phone: { sf: "iphone", svg: '<rect x="9" y="3" width="14" height="26" rx="3"/><path d="M14 25.5h4"/>' },
  };

  function resolve(name) {
    var entry = symbols[name] || symbols.info;
    return entry.alias ? Object.assign({}, symbols[entry.alias], { sf: entry.sf }) : entry;
  }

  /** Inline SVG markup for a semantic symbol. */
  function icon(name, extraClass) {
    var entry = resolve(name);
    return '<svg class="sym ' + (extraClass || "") + '" viewBox="0 0 32 32" aria-hidden="true" data-sf="' +
      entry.sf + '">' + entry.svg + "</svg>";
  }

  /** Semantic name to SF Symbol name, for documentation and native clients. */
  function mapping() {
    return Object.keys(symbols).map(function (k) { return { name: k, sfSymbol: symbols[k].sf }; });
  }

  H.symbols = { icon: icon, mapping: mapping };
})((window.Habiwise = window.Habiwise || {}));
