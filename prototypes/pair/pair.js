(function () {
  "use strict";
  var message = document.getElementById("message");
  function say(text, error) { message.textContent = text; message.classList.toggle("error", !!error); }
  function post(path, body) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}), credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (d) { return { status: r.status, data: d }; }); });
  }

  var form = document.getElementById("form");
  if (form) {
    var code = document.getElementById("code");
    var go = document.getElementById("go");
    code.addEventListener("input", function () {
      code.value = code.value.replace(/\D/g, "").slice(0, 6);
      go.disabled = code.value.length !== 6;
      say("");
    });
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      go.disabled = true;
      post("/api/pair", { code: code.value }).then(function (r) {
        if (r.status === 200) { window.location.replace("/"); return; }
        if (r.status === 429) say("Te veel pogingen. Vraag over een paar minuten een nieuwe code op het scherm.", true);
        else say("Dat is niet de code op het scherm. Controleer hem of vraag een nieuwe code.", true);
        code.select();
      }).catch(function () { say("Geen verbinding met Habiwise.", true); go.disabled = false; });
    });
  }

  var digits = document.getElementById("digits");
  if (digits) {
    var left = document.getElementById("left");
    var end = 0;
    var timer = null;
    function tick() {
      var s = Math.max(0, Math.round((end - Date.now()) / 1000));
      if (!s) { digits.textContent = "······"; left.textContent = "De code is verlopen."; clearInterval(timer); return; }
      left.textContent = "Nog " + Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") + " geldig";
    }
    function fresh() {
      post("/api/pair/code").then(function (r) {
        if (r.status !== 200) { digits.textContent = "······"; left.textContent = ""; say(r.status === 429 ? "Even geduld: koppelen is tijdelijk geblokkeerd na te veel foute pogingen." : "Er is geen code gemaakt.", true); return; }
        say("");
        digits.textContent = r.data.code;
        end = Date.now() + r.data.expiresIn * 1000;
        clearInterval(timer); timer = setInterval(tick, 1000); tick();
      }).catch(function () { say("Geen verbinding met Habiwise.", true); });
    }
    document.getElementById("again").addEventListener("click", fresh);
    fresh();
  }
})();
