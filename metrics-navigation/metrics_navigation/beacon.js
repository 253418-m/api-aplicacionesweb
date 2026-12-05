(() => {
  const script = document.currentScript;
  if (!script?.dataset.context || navigator.globalPrivacyControl || navigator.doNotTrack === "1"
      || !globalThis.crypto?.randomUUID || window.top !== window.self) return;

  const project = script.dataset.project;
  const endpoint = new URL("collect", script.src);
  const now = Date.now();
  let profile;
  try {
    const key = "cms-audience:" + project;
    profile = JSON.parse(localStorage.getItem(key) || "null");
    if (!profile || now - profile.created >= 30 * 86400000) {
      profile = { visitor: crypto.randomUUID(), created: now };
    }
    if (!profile.session || now - profile.seen >= 1800000 || now - profile.started >= 14400000) {
      profile.session = crypto.randomUUID();
      profile.started = now;
    }
    profile.seen = now;
    localStorage.setItem(key, JSON.stringify(profile));
  } catch {
    return; // Do not substitute a fingerprint when storage is blocked.
  }

  const view = { context: script.dataset.context, visitor: profile.visitor,
    session: profile.session, view_id: crypto.randomUUID() };
  let visibleSince = document.hidden ? null : performance.now();
  let duration = 0;
  let clicked = false;
  let lastSent;
  function send(engagement = false) {
    const current = performance.now();
    const dwell = Math.min(14400000, Math.round(duration + (visibleSince === null ? 0 : current - visibleSince)));
    const payload = JSON.stringify({ ...view, ...(engagement ? { dwell_ms: dwell } : {}), conversion: clicked });
    if (payload === lastSent) return;
    lastSent = payload;
    fetch(endpoint, { method: "POST", headers: { "Content-Type": "text/plain" }, body: payload,
      credentials: "omit", referrerPolicy: "no-referrer", keepalive: true })
      .then(response => { if (!response.ok && lastSent === payload) lastSent = undefined; })
      .catch(() => { if (lastSent === payload) lastSent = undefined; });
  }
  send();
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && visibleSince !== null) {
      duration += performance.now() - visibleSince;
      visibleSince = null;
      send(true);
    } else if (!document.hidden && visibleSince === null) {
      visibleSince = performance.now();
    }
  });
  window.addEventListener("pagehide", () => send(true));
  setInterval(() => { if (!document.hidden) send(true); }, 15000);
  if (script.dataset.goal) {
    document.addEventListener("click", event => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (!event.isTrusted || clicked || link?.href !== script.dataset.goal) return;
      clicked = true;
      send(true);
    }, { capture: true });
  }
})();
