const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");
const { randomUUID } = require("node:crypto");

const { join } = require("node:path");

const loader = readFileSync(join(__dirname, "../../static-sites-generator/site_generator/consent.js"), "utf8");
const beacon = readFileSync(join(__dirname, "../metrics_navigation/beacon.js"), "utf8");
const preference = "cms-audience-consent:v1";
const profile = "cms-audience:personal-blog";

function tab(values, { gpc, dnt, blocked, delayed } = {}) {
  const storage = new Proxy({
    getItem: key => values[key] ?? null,
    setItem: (key, value) => { values[key] = value; },
    removeItem: key => { delete values[key]; },
  }, { ownKeys: () => Reflect.ownKeys(values), getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }) });
  const window = new EventTarget();
  window.top = window.self = window;
  const buttons = [new EventTarget(), new EventTarget()];
  const status = {};
  const config = { dataset: { project: "personal-blog", context: "signed", goal: "",
    beacon: "https://metrics.example/v1/beacon.js?v=consent-1" }, after() {} };
  const requests = [];
  const timers = new Map();
  let pending;
  let ids = 0;
  let added = 0;
  const document = Object.assign(new EventTarget(), {
    currentScript: config,
    createElement: tag => tag === "script" ? { dataset: {}, remove() {} } : {
      style: {}, querySelectorAll: () => buttons,
      querySelector: selector => selector === "summary" ? { focus() {} } : status,
    },
    head: { append(script) {
      added++;
      pending = () => {
        document.currentScript = script;
        runInNewContext(beacon, env);
      };
      if (!delayed) pending();
    } },
  });
  const env = { window, document, navigator: { globalPrivacyControl: gpc, doNotTrack: dnt },
    crypto: { randomUUID() { ids++; return randomUUID(); } }, AbortController, performance, URL,
    setInterval: fn => { const key = Symbol(); timers.set(key, fn); return key; },
    clearInterval: key => timers.delete(key),
    fetch: (url, options) => { requests.push({ url, options }); return Promise.resolve({ ok: true }); },
    get localStorage() { if (blocked) throw new Error("denied"); return storage; },
  };
  runInNewContext(loader, env);
  return { requests, timers, get ids() { return ids; }, get added() { return added; },
    accept: () => buttons[0].dispatchEvent(new Event("click")),
    reject: () => buttons[1].dispatchEvent(new Event("click")),
    change: () => window.dispatchEvent(Object.assign(new Event("storage"),
      { key: preference, newValue: values[preference] })),
    pagehide: () => window.dispatchEvent(new Event("pagehide")),
    loaded: () => pending(),
  };
}

test("explicit choice, persistence, cross-tab withdrawal and cleanup", () => {
  const values = {};
  const first = tab(values);
  assert.deepEqual([first.added, first.ids, first.requests.length], [0, 0, 0]);
  first.reject();
  assert.equal(values[preference], "rejected");
  const second = tab(values);
  assert.deepEqual([second.added, second.ids, second.requests.length], [0, 0, 0]);
  first.accept();
  assert.equal(first.requests[0].url.href, "https://metrics.example/v1/collect");
  assert.equal(first.requests[0].options.credentials, "omit");
  assert.ok(values[profile]);
  second.change();
  assert.equal(second.requests.length, 1);
  assert.equal(tab(values).requests.length, 1);
  values["cms-audience:cms-product"] = "old";
  second.reject();
  first.pagehide(); // The write is visible before the storage event arrives.
  assert.equal(first.requests.length, 1);
  first.change();
  first.pagehide();
  assert.equal(first.requests.length, 1);
  assert.equal(first.timers.size + second.timers.size, 0);
  assert.equal(first.requests[0].options.signal.aborted, true);
  assert.deepEqual(values, { [preference]: "rejected" });
});

test("withdrawal during script loading prevents events and identifiers", () => {
  const values = {};
  const page = tab(values, { delayed: true });
  page.accept();
  page.reject();
  page.loaded();
  assert.deepEqual([page.added, page.ids, page.requests.length, page.timers.size], [1, 0, 0, 0]);
});

test("GPC, DNT and blocked storage override a saved acceptance", () => {
  for (const config of [{ gpc: true }, { dnt: "1" }, { blocked: true }]) {
    const values = { [preference]: "accepted", [profile]: "old" };
    const page = tab(values, config);
    assert.deepEqual([page.added, page.ids, page.requests.length], [0, 0, 0]);
    if (!config.blocked) assert.equal(values[profile], undefined);
  }
});
