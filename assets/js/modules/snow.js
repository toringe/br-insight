/**
 * Snow — slow falling flakes (the Christmas stand-in for rain).
 *
 * Same shell contract as rain.js: a fixed full-viewport layer
 * (.fx-layer--snow, z-index 80, pointer-events none) holding TWO depth
 * planes — .fx-snow--far reads soft and slow behind a CSS blur, .fx-snow--near
 * is the foreground — painted in one rAF loop with the same runtime
 * discipline: ~30fps cap, full pause on a hidden tab, debounced DPR-aware
 * resize, and the FPS watchdog ladder. Flakes are soft round sprites
 * rendered once and stamped with drawImage; each falls at a fraction of
 * the rain's speed and sways sideways on its own sine.
 *
 * Density math, watchdog ladder and cadence constants are shared with the
 * rain (imported from rain.js) so the two effects cannot drift apart.
 *
 * Pure helpers are exported for the test harness; importing this module
 * never touches the DOM — createSnow() must be called explicitly.
 */

import {
  DPR_CAP,
  RESIZE_DEBOUNCE_MS,
  TARGET_INTERVAL_MS,
  WATCHDOG_MIN_SAMPLES,
  WATCHDOG_WINDOW_MS,
  downgradeTier,
  dropsForWidth,
  splitDrops,
  watchdogVerdict,
} from "./rain.js";

const SPRITE_PX = 64; // logical size of the pre-rendered flake sprite

// Per-plane look: far flakes are small, slow and dim (the CSS blur sells the
// focus falloff); near flakes are larger and brighter. vy is px/s at speed 1
// — roughly a third of the rain's, which is what makes the fall read as snow.
const PLANES = [
  { speedScale: 0.45, rMin: 0.9, rMax: 1.6, alphaBase: 0.35, alphaRange: 0.3 },
  { speedScale: 1.0, rMin: 1.6, rMax: 3.0, alphaBase: 0.55, alphaRange: 0.4 },
];

/** Sideways offset (px) of a flake ``seconds`` into its sway. */
export function swayOffset(flake, seconds) {
  return Math.sin(seconds * flake.swayFreq + flake.phase) * flake.swayAmp;
}

export function createSnow(doc, opts = {}) {
  try {
    return buildSnow(doc, opts);
  } catch {
    return { stop() {} };
  }
}

function buildSnow(doc, opts = {}) {
  const win = doc.defaultView;
  if (!win) return { stop() {} };

  const speed = Number(opts.speed) > 0 ? Number(opts.speed) : 1;
  const sway = Number.isFinite(Number(opts.sway)) ? Number(opts.sway) : 1;
  const tierAuto = opts.tierAuto !== false;
  let density = Math.max(1, Math.round(Number(opts.density) || 0));

  const shell = doc.createElement("div");
  shell.className = "fx-layer fx-layer--snow";

  const canvases = [];
  const ctxs = [];
  for (const plane of ["far", "near"]) {
    const canvas = doc.createElement("canvas");
    canvas.id = `fx-snow--${plane}`;
    canvas.className = `fx-snow fx-snow--${plane}`;
    canvas.setAttribute("aria-hidden", "true");
    shell.appendChild(canvas);
    canvases.push(canvas);
    ctxs.push(canvas.getContext("2d", { alpha: true }));
  }
  doc.body.appendChild(shell);

  if (ctxs.some((c) => !c)) {
    shell.remove();
    return { stop() {} };
  }

  let cssWidth = 0;
  let cssHeight = 0;
  let layers = [[], []]; // [far, near] flake arrays
  let tierDowns = 0;
  let sprite = null;
  let clock = 0; // sway time; advances only while the loop runs

  function newFlake(planeIx, fromTop) {
    const p = PLANES[planeIx];
    const r = p.rMin + Math.random() * (p.rMax - p.rMin);
    return {
      x: Math.random() * (cssWidth + 40) - 20,
      y: fromTop ? -r * 2 : Math.random() * cssHeight,
      r,
      vy: (38 + Math.random() * 46) * speed * p.speedScale,
      wind: -3 - Math.random() * 3, // gentle leftward breeze, px/s
      alpha: p.alphaBase + Math.random() * p.alphaRange,
      swayAmp: (6 + Math.random() * 14) * sway * p.speedScale,
      swayFreq: 0.4 + Math.random() * 0.7,
      phase: Math.random() * Math.PI * 2,
    };
  }

  function makeLayers(counts) {
    return layers.map((old, ix) => {
      const next = old.slice(0, counts[ix]);
      while (next.length < counts[ix]) next.push(newFlake(ix, false));
      return next;
    });
  }

  function reseed() {
    layers = makeLayers(splitDrops(dropsForWidth(density, cssWidth)));
  }

  /** Soft white dot: a radial falloff stamped once per flake per frame. */
  function makeSprite(dpr) {
    const size = Math.round(SPRITE_PX * dpr);
    const canvas = doc.createElement("canvas");
    canvas.width = size;
    canvas.height = size;
    const g = canvas.getContext("2d");
    const half = size / 2;
    const grad = g.createRadialGradient(half, half, 0, half, half, half);
    grad.addColorStop(0, "rgba(255, 255, 255, 1)");
    grad.addColorStop(0.45, "rgba(255, 255, 255, .9)");
    grad.addColorStop(1, "rgba(255, 255, 255, 0)");
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    return canvas;
  }

  function resize() {
    cssWidth = win.innerWidth;
    cssHeight = win.innerHeight;
    const dpr = Math.min(DPR_CAP, win.devicePixelRatio || 1);
    for (const canvas of canvases) {
      canvas.width = Math.round(cssWidth * dpr);
      canvas.height = Math.round(cssHeight * dpr);
    }
    for (const ctx of ctxs) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    sprite = makeSprite(dpr);
    reseed();
  }

  // --- Frame loop -----------------------------------------------------------

  let rafId = 0;
  let running = false;
  let pausedForPerf = false;
  let lastTime = 0;
  let acc = 0;
  let samples = [];

  function pruneSamples(now) {
    while (samples.length && now - samples[0].t > WATCHDOG_WINDOW_MS) {
      samples.shift();
    }
  }

  function watchdog(now) {
    if (!tierAuto || pausedForPerf) return;
    pruneSamples(now);
    if (samples.length < WATCHDOG_MIN_SAMPLES) return;
    const avg =
      samples.reduce((total, s) => total + s.dt, 0) / samples.length;
    const verdict = watchdogVerdict(avg, tierDowns);
    if (verdict === "downgrade") {
      tierDowns += 1;
      density = downgradeTier(density);
      reseed();
      samples = [];
    } else if (verdict === "pause") {
      pausedForPerf = true;
      stopLoop();
      console.info(
        "[bri] snow paused: sustained frame average over budget",
      );
    }
  }

  function paint(stepMs) {
    const seconds = Math.min(stepMs, 100) / 1000;
    clock += seconds;
    for (let ix = 0; ix < layers.length; ix += 1) {
      const ctx = ctxs[ix];
      const flakes = layers[ix];
      ctx.clearRect(0, 0, cssWidth, cssHeight);
      for (const flake of flakes) {
        flake.y += flake.vy * seconds;
        flake.x += flake.wind * seconds;
        const sx = flake.x + swayOffset(flake, clock);
        if (
          flake.y - flake.r > cssHeight ||
          sx < -flake.r * 4 ||
          sx > cssWidth + flake.r * 4
        ) {
          Object.assign(flake, newFlake(ix, true));
          continue;
        }
        ctx.globalAlpha = flake.alpha;
        ctx.drawImage(
          sprite,
          sx - flake.r,
          flake.y - flake.r,
          flake.r * 2,
          flake.r * 2,
        );
      }
      ctx.globalAlpha = 1;
    }
  }

  function frame(now) {
    if (!running) return;
    rafId = win.requestAnimationFrame(frame);
    if (!lastTime) {
      lastTime = now;
      return;
    }
    const dt = now - lastTime;
    lastTime = now;
    if (dt > 1000) { // long tab stall: resync instead of a giant step
      acc = 0;
      samples = [];
      return;
    }
    acc += dt;
    samples.push({ t: now, dt });
    if (acc >= TARGET_INTERVAL_MS) {
      acc %= TARGET_INTERVAL_MS;
      watchdog(now);
      if (!running) return; // watchdog may have paused us
      paint(dt);
    }
  }

  function startLoop() {
    if (running || pausedForPerf) return;
    running = true;
    lastTime = 0;
    acc = 0;
    rafId = win.requestAnimationFrame(frame);
  }

  function stopLoop() {
    running = false;
    win.cancelAnimationFrame(rafId);
  }

  // --- Lifecycle ------------------------------------------------------------

  let resizeTimer = 0;
  function onResize() {
    win.clearTimeout(resizeTimer);
    resizeTimer = win.setTimeout(resize, RESIZE_DEBOUNCE_MS);
  }

  function onVisibility() {
    if (doc.hidden) stopLoop();
    else startLoop();
  }

  resize();
  doc.addEventListener("visibilitychange", onVisibility);
  win.addEventListener("resize", onResize);
  startLoop();

  return {
    stop() {
      stopLoop();
      doc.removeEventListener("visibilitychange", onVisibility);
      win.removeEventListener("resize", onResize);
      win.clearTimeout(resizeTimer);
      shell.remove();
    },
  };
}
