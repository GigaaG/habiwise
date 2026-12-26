(function () {
  "use strict";
  var message = document.getElementById("message");
  function say(text, error) { message.textContent = text; message.classList.toggle("error", !!error); }
  function post(path, body) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}), credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (d) { return { status: r.status, data: d }; }); });
  }

  // The phone: six digits, then it continues by itself.
  var form = document.getElementById("form");
  if (form) {
    var code = document.getElementById("code");
    var go = document.getElementById("go");
    var busy = false;
    function submit() {
      if (busy || code.value.length !== 6) return;
      busy = true; go.disabled = true;
      post("/api/pair", { code: code.value }).then(function (r) {
        if (r.status === 200) {
          try { sessionStorage.setItem("hwPaired", "1"); } catch (e) { /* private mode */ }
          window.location.replace("/");
          return;
        }
        busy = false;
        code.classList.remove("wrong"); void code.offsetWidth; code.classList.add("wrong");
        if (r.status === 429) say("Te veel pogingen. Vraag over een paar minuten een nieuwe code op het scherm.", true);
        else say("Dat is niet de code op het scherm. Controleer hem of vraag een nieuwe code.", true);
        code.select();
      }).catch(function () { busy = false; say("Geen verbinding met Habiwise.", true); go.disabled = false; });
    }
    code.addEventListener("input", function () {
      code.value = code.value.replace(/\D/g, "").slice(0, 6);
      go.disabled = code.value.length !== 6;
      say("");
      if (code.value.length === 6) submit();
    });
    form.addEventListener("submit", function (event) { event.preventDefault(); submit(); });
    document.getElementById("help").addEventListener("click", function (event) {
      event.preventDefault(); document.getElementById("helptext").hidden = false;
    });
  }

  // The screen in the house.
  var digits = document.getElementById("digits");
  if (digits) {
    var left = document.getElementById("left");
    var end = 0;
    var timer = null;
    function clear(text) { digits.textContent = "······"; left.textContent = text || ""; clearInterval(timer); }
    function tick() {
      var s = Math.max(0, Math.round((end - Date.now()) / 1000));
      if (!s) { clear("De code is verlopen. Kies Nieuwe code."); return; }
      left.textContent = "Nog " + Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") + " geldig, werkt één keer";
    }
    function fresh() {
      post("/api/pair/code").then(function (r) {
        if (r.status !== 200) { clear(); say(r.status === 429 ? "Koppelen is tijdelijk geblokkeerd na te veel foute pogingen. Probeer het over een paar minuten opnieuw." : "Er is geen code gemaakt.", true); return; }
        say("");
        digits.textContent = r.data.code;
        var names = (r.data.addresses || []).map(function (a) { return a.replace(/^http:\/\//, "").replace(/\/$/, ""); });
        document.getElementById("url").textContent = names.length > 1 ? names[0] + " (of " + names.slice(1).join(", ") + ")" : names.join("");
        if (r.data.qr) document.getElementById("qr").innerHTML = r.data.qr;
        end = Date.now() + r.data.expiresIn * 1000;
        clearInterval(timer); timer = setInterval(tick, 1000); tick();
      }).catch(function () { say("Geen verbinding met Habiwise.", true); });
    }
    document.getElementById("again").addEventListener("click", fresh);
    fresh();
  }
})();
