/*
 * Locally generated illustrations for fictional news stories. Each art key
 * picks a palette, a simple scene motif and a subject symbol. They stand in
 * for editorial photography, are original to Habiwise and are labelled as
 * illustrations in the studio. A real feed would supply licensed images.
 */
(function (H) {
  "use strict";

  var ART = {
    traffic: { sky: ["#0d1d3f", "#3a5a8c", "#e59a6a"], motif: "road", symbol: "traffic-light" },
    winter: { sky: ["#0b2346", "#3f76ad", "#cfe6f5"], motif: "snow", symbol: "snow" },
    "energy-home": { sky: ["#1a1430", "#5a3a6e", "#f0a868"], motif: "houses", symbol: "bolt" },
    "ice-rink": { sky: ["#060b1f", "#1d2f63", "#6f8fd0"], motif: "lights", symbol: "skate" },
    market: { sky: ["#1b0f17", "#6b2f2a", "#f2b36b"], motif: "stalls", symbol: "star" },
    recycling: { sky: ["#0b1f1a", "#1f5a46", "#9bd3a8"], motif: "hills", symbol: "waste" },
    roadworks: { sky: ["#1a1210", "#6a3518", "#f39b4a"], motif: "road", symbol: "roadworks" },
    charging: { sky: ["#071a22", "#14506a", "#7fd6d0"], motif: "houses", symbol: "plug" },
  };

  function motif(kind) {
    switch (kind) {
      case "road":
        return '<path d="M0 700 L460 420 H620 L1080 700 Z" fill="rgba(10,12,20,.72)"/>' +
          '<path d="M540 430 V470 M540 500 V560 M540 600 V700" stroke="rgba(255,255,255,.55)" stroke-width="10" stroke-dasharray="40 34"/>';
      case "snow": {
        var flakes = "";
        for (var i = 0; i < 46; i++) {
          flakes += '<circle cx="' + ((i * 197) % 1080) + '" cy="' + ((i * 89) % 520) + '" r="' + (2 + (i % 4)) + '" fill="rgba(255,255,255,.7)"/>';
        }
        return flakes + '<path d="M0 560 C240 480 420 600 640 520 S960 470 1080 540 V700 H0 Z" fill="rgba(235,245,255,.82)"/>';
      }
      case "houses":
        return '<path d="M0 520 H1080 V700 H0 Z" fill="rgba(8,10,18,.78)"/>' +
          [80, 300, 760, 930].map(function (hx, j) {
            var h = 140 + (j % 2) * 40;
            return '<path d="M' + hx + " " + (520 - h) + " l70 -60 l70 60 v" + h + " h-140 Z" + '" fill="rgba(8,10,18,.9)"/>' +
              '<rect x="' + (hx + 30) + '" y="' + (560 - h) + '" width="30" height="34" fill="#ffd27a" opacity=".85"/>';
          }).join("");
      case "lights": {
        var bulbs = "";
        for (var b = 0; b <= 24; b++) {
          var t = b / 24;
          bulbs += '<circle cx="' + (t * 1080) + '" cy="' + (150 + Math.sin(t * Math.PI) * 120) + '" r="7" fill="#ffe2a0"/>';
        }
        return bulbs + '<ellipse cx="540" cy="640" rx="620" ry="130" fill="rgba(200,225,255,.35)"/>';
      }
      case "stalls":
        return '<path d="M0 560 H1080 V700 H0 Z" fill="rgba(20,8,10,.75)"/>' +
          [40, 300, 560, 820].map(function (sx) {
            return '<path d="M' + sx + " 440 l110 -70 l110 70 Z" + '" fill="#c8463a"/><rect x="' + (sx + 20) + '" y="440" width="180" height="120" fill="rgba(20,8,10,.85)"/>';
          }).join("");
      default:
        return '<path d="M0 540 C300 460 520 580 760 500 S1000 480 1080 520 V700 H0 Z" fill="rgba(5,20,14,.6)"/>';
    }
  }

  /** Illustration markup for an art key, sized by CSS. */
  function news(art) {
    var a = ART[art] || ART.recycling;
    var id = "art-" + (art || "default");
    return '<svg class="illustration" viewBox="0 0 1080 700" preserveAspectRatio="xMidYMid slice" aria-hidden="true">' +
      '<defs><linearGradient id="' + id + '" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="' + a.sky[0] + '"/>' +
      '<stop offset=".4" stop-color="' + a.sky[1] + '"/><stop offset=".72" stop-color="' + a.sky[2] + '"/></linearGradient></defs>' +
      '<rect width="1080" height="700" fill="url(#' + id + ')"/>' +
      '<circle cx="820" cy="190" r="150" fill="rgba(255,255,255,.08)"/><circle cx="220" cy="120" r="80" fill="rgba(255,255,255,.05)"/>' +
      '<g transform="translate(0 -170)">' + motif(a.motif) + '</g><rect y="520" width="1080" height="180" fill="rgba(5,7,13,.6)"/>' +
      '<g transform="translate(780 40) scale(5.5)" color="rgba(255,255,255,.9)">' + H.symbols.icon(a.symbol).replace('class="sym ', 'width="32" height="32" class="sym ') + "</g></svg>";
  }

  H.artwork = { news: news };
})((window.Habiwise = window.Habiwise || {}));
