(() => {
  const config = document.currentScript;
  const preference = "cms-audience-consent:v1";
  const settings = document.createElement("details");
  settings.style.cssText = "max-width:65ch;margin:1rem auto;padding:0 1rem;overflow-wrap:anywhere";
  settings.innerHTML = `
    <summary>Privacidad de estadísticas</summary>
    <p>Si aceptas, usaremos identificadores aleatorios en este navegador para medir visitas,
    tiempo de lectura y, en la página del CMS, clics hacia el acceso. Eliminamos diariamente las observaciones de más de 90 días, aunque pueden permanecer temporalmente en respaldos cifrados. Puedes retirar tu consentimiento aquí en cualquier momento. Esto detiene la recopilación futura, pero no elimina automáticamente las observaciones anteriores.</p>
    <button type="button" style="font:inherit;margin:.25rem">Aceptar</button>
    <button type="button" style="font:inherit;margin:.25rem">Rechazar</button>
    <p role="status"></p>`;
  const [accept, reject] = settings.querySelectorAll("button");
  const status = settings.querySelector('[role="status"]');
  config.after(settings);

  let beacon;
  let controller;
  let storageFailed = false;
  function stop() {
    controller?.abort();
    beacon?.remove();
    controller = beacon = undefined;
  }
  function refresh() {
    let choice;
    let available = false;
    try {
      choice = localStorage.getItem(preference);
      available = !storageFailed && window.top === window.self && navigator.globalPrivacyControl !== true
        && navigator.doNotTrack !== "1" && window.doNotTrack !== "1" && !!globalThis.crypto?.randomUUID;
      if (!available || choice !== "accepted") {
        const keys = Object.keys(localStorage);
        for (const key of keys) {
          if (key.startsWith("cms-audience:")) localStorage.removeItem(key);
        }
      }
    } catch {
      available = false;
    }

    if (!available || choice !== "accepted") {
      stop();
    } else if (!beacon) {
      controller = new AbortController();
      beacon = document.createElement("script");
      beacon.analyticsSignal = controller.signal;
      for (const key of ["project", "context", "goal"]) beacon.dataset[key] = config.dataset[key];
      beacon.referrerPolicy = "no-referrer";
      beacon.src = config.dataset.beacon;
      document.head.append(beacon);
    }
    accept.disabled = reject.disabled = !available;
    reject.textContent = available && choice === "accepted" ? "Retirar consentimiento" : "Rechazar";
    status.textContent = !available ? "Estadísticas desactivadas por la configuración del navegador."
      : choice === "accepted" ? "Estadísticas permitidas."
      : choice === "rejected" ? "Estadísticas rechazadas." : "";
    return choice;
  }
  function choose(choice) {
    try {
      localStorage.setItem(preference, choice);
    } catch {
      storageFailed = true;
      stop();
      if (choice === "rejected") {
        try { localStorage.removeItem(preference); } catch { /* Storage is inaccessible. */ }
      }
      refresh();
      status.textContent = "No se pudo guardar la preferencia en este navegador.";
      return;
    }
    refresh();
    settings.open = false;
    settings.querySelector("summary").focus();
  }
  accept.addEventListener("click", () => choose("accepted"));
  reject.addEventListener("click", () => choose("rejected"));
  window.addEventListener("storage", event => {
    if (event.key === preference || event.key === null) {
      if (event.newValue !== "accepted") stop();
      refresh();
    }
  });
  window.addEventListener("pageshow", refresh);
  settings.open = !refresh() && !accept.disabled;
})();
