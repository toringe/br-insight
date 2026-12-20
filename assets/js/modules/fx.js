/**
 * Cinematic FX orchestrator (Task 13).
 *
 * Reads window.__FX__ (build-time serialization of SiteConfig.fx) and owns
 * what actually runs: the persisted atmosphere toggle and
 * prefers-reduced-motion both blanket-disable every effect. Effect visuals
 * themselves live in CSS behind data-fx-* presence flags on <html>; this
 * module only syncs those flags and manages the precipitation canvas
 * lifecycle — rain, or snow while fx.christmas is enabled.
 *
 * Gating precedence (any one kill = everything off):
 *   1. no window.__FX__              -> nothing configured
 *   2. localStorage bri:atmosphere=0 -> html[data-fx-off]
 *   3. prefers-reduced-motion: reduce-> html[data-fx-off]
 *
 * Exports pure helpers for tests; exposes init() as the only runtime entry.
 */

const STORAGE_KEY = "bri:atmosphere";
// Each name maps to its html flag as data-fx-<name>.
const EFFECTS = ["rain", "snow", "scanlines", "grain", "flicker",
                 "santa", "snowcap", "lights"];

export function loadPref(store) {
  if (!store) return true;
  try {
    const raw = store.getItem(STORAGE_KEY);
    return raw === null || raw === undefined ? true : raw === "1";
  } catch {
    return true;
  }
}

export function savePref(store, on) {
  if (!store) return;
  try {
    store.setItem(STORAGE_KEY, on ? "1" : "0");
  } catch {}
}

/** Pure gating matrix: config (null/full/partial) x user environment.
 *
 * fx.christmas.enabled is the seasonal switch: it takes over the
 * precipitation (snow instead of rain — the two never run together) and
 * brings the holiday details (santa hat, header snow cap, hero lights). */
export function resolve(config, env = {}) {
  const active = {
    rain: false,
    snow: false,
    scanlines: false,
    grain: false,
    flicker: false,
    welcome: false,
    santa: false,
    snowcap: false,
    lights: false,
  };
  if (!config || config.enabled !== true) {
    return { configured: false, blanketOff: true, active };
  }
  const blanketOff =
    env.reduced === true || env.atmosphere === false;
  if (blanketOff) return { configured: true, blanketOff: true, active };
  const xmas = config.christmas?.enabled === true ? config.christmas : null;
  active.rain = !xmas && config.rain?.enabled === true;
  active.snow = xmas?.snow?.enabled === true;
  active.scanlines = config.scanlines?.enabled === true;
  active.grain = config.grain?.enabled === true;
  active.flicker = config.flicker?.enabled === true;
  active.welcome = active.flicker && config.flicker.welcome === true;
  active.santa = xmas?.santa_hat?.enabled === true;
  active.snowcap = xmas?.snow_cap?.enabled === true;
  active.lights = xmas?.lights?.enabled === true;
  return { configured: true, blanketOff: false, active };
}

/** Sync the data-fx-* contract on <html>. Idempotent; also strips stale
 * build-time attributes when the effective state turns them off. */
export function applyFx(htmlEl, resolved) {
  for (const name of EFFECTS) {
    setFlag(htmlEl, `data-fx-${name}`, resolved.active[name]);
  }
  setFlag(htmlEl, "data-fx-welcome", resolved.active.welcome);
  // Blanket off only means something when FX was configured at all.
  setFlag(htmlEl, "data-fx-off", resolved.configured && resolved.blanketOff);
}

function setFlag(htmlEl, name, on) {
  if (on) htmlEl.setAttribute(name, "");
  else htmlEl.removeAttribute(name);
}

/** Static overlays live only while their effect is effectively on: fx.js
 * mounts/removes the shells; CSS owns all visuals behind the html flags. */
function syncStaticLayer(doc, cls, wanted) {
  const existing = doc.querySelector("." + cls);
  if (wanted && !existing) {
    const el = doc.createElement("div");
    el.className = "fx-layer " + cls;
    el.setAttribute("aria-hidden", "true");
    (doc.body || doc.documentElement).appendChild(el);
  } else if (!wanted && existing) {
    existing.remove();
  }
}

function storage(doc) {
  try {
    return doc.defaultView.localStorage || null;
  } catch {
    return null;
  }
}

export function init(doc = document) {
  const win = doc.defaultView || {};
  const config = win.__FX__;
  if (!config || config.enabled !== true) return; // fx disabled at build

  const htmlEl = doc.documentElement;
  const btns = doc.querySelectorAll("[data-fx-toggle]");
  const store = storage(doc);
  const media =
    typeof win.matchMedia === "function"
      ? win.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

  let precipHandle = null;
  let precipKind = ""; // "" | "rain" | "snow"
  let precipGeneration = 0;

  // Exactly one canvas engine runs: snow while christmas is on, rain
  // otherwise. Each loads lazily; the generation counter discards an import
  // that resolves after the state has moved on.
  const PRECIPITATION = {
    rain: {
      module: "./rain.js",
      create: "createRain",
      opts: (cfg) => ({
        density: cfg.rain.density,
        speed: cfg.rain.speed,
        tierAuto: cfg.rain.tier_auto,
      }),
    },
    snow: {
      module: "./snow.js",
      create: "createSnow",
      opts: (cfg) => ({
        density: cfg.christmas.snow.density,
        speed: cfg.christmas.snow.speed,
        sway: cfg.christmas.snow.sway,
        tierAuto: cfg.christmas.snow.tier_auto,
      }),
    },
  };

  const stopPrecipitation = () => {
    precipGeneration += 1;
    if (precipHandle) {
      precipHandle.stop();
      precipHandle = null;
    }
  };

  const startPrecipitation = (kind) => {
    const spec = PRECIPITATION[kind];
    const gen = ++precipGeneration;
    import(spec.module)
      .then((mod) => {
        if (gen !== precipGeneration || precipHandle) return; // superseded
        precipHandle = mod[spec.create](doc, spec.opts(config));
      })
      .catch((error) => {
        // Enhancement only — but never fully silent while debugging is hard.
        console.warn(`[bri] fx ${kind} unavailable`, error);
      });
  };

  const syncPrecipitation = (resolved) => {
    const kind = resolved.active.snow
      ? "snow"
      : resolved.active.rain
        ? "rain"
        : "";
    if (kind === precipKind) return;
    precipKind = kind;
    stopPrecipitation();
    if (kind) startPrecipitation(kind);
  };

  const sync = () => {
    const atmosphereOn = loadPref(store);
    const resolved = resolve(config, {
      atmosphere: atmosphereOn,
      reduced: media ? media.matches : false,
    });
    applyFx(htmlEl, resolved);
    try {
      syncStaticLayer(doc, "fx-layer--scanlines", resolved.active.scanlines);
      syncStaticLayer(doc, "fx-layer--grain", resolved.active.grain);
    } catch {} // enhancement only
    for (const btn of btns) btn.setAttribute("aria-pressed", String(atmosphereOn));
    syncPrecipitation(resolved);
  };

  const toggleAtmosphere = () => {
    savePref(store, !loadPref(store));
    sync();
  };

  for (const btn of btns) btn.addEventListener("click", toggleAtmosphere);

  if (media && typeof media.addEventListener === "function") {
    media.addEventListener("change", sync);
  }

  sync();
}
