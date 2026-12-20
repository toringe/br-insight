"""Task 13 cinematic FX: build-time config injection (__FX__ payload + html
presence flags), fx.js gating matrix, and pure rain.js helpers (run under
Node, following the subprocess harness established in test_reading_ux.py)."""

import json
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from br_insight.config import SiteConfig
from br_insight.render import REPO_ROOT


# ---------------------------------------------------------------------------
# Helpers / shared fixtures
# ---------------------------------------------------------------------------


FX_TOGGLE_KNOBS = ("santa_hat", "snow_cap", "lights")


def _patched_fx(fx, *, enabled=True, rain=True, scanlines=True, grain=True,
                flicker=True, welcome=True, christmas=None, snow=None,
                santa_hat=None, snow_cap=None, lights=None):
    """A SiteConfig.fx copy with individual effect flags flipped.

    ``None`` (the default) keeps the shipped value, so tests that describe
    the plain rain site pass ``christmas=False`` explicitly and never
    depend on the season the real ``site.yaml`` is in.
    """
    christmas_fx = fx.christmas
    if christmas is not None:
        christmas_fx = replace(christmas_fx, enabled=christmas)
    if snow is not None:
        christmas_fx = replace(
            christmas_fx, snow=replace(christmas_fx.snow, enabled=snow)
        )
    for knob, flag in zip(FX_TOGGLE_KNOBS, (santa_hat, snow_cap, lights)):
        if flag is not None:
            christmas_fx = replace(
                christmas_fx,
                **{knob: type(getattr(fx.christmas, knob))(enabled=flag)},
            )
    return type(fx)(
        enabled=enabled,
        atmosphere_toggle=fx.atmosphere_toggle,
        rain=replace(fx.rain, enabled=rain),
        flicker=type(fx.flicker)(enabled=flicker, welcome=welcome),
        scanlines=type(fx.scanlines)(enabled=scanlines),
        grain=type(fx.grain)(enabled=grain),
        christmas=christmas_fx,
    )


def _expected_fx_payload():
    """The single source of truth: exactly what SiteConfig.fx must serialize."""
    site = SiteConfig.load(REPO_ROOT)
    return {
        "enabled": site.fx.enabled,
        "rain": {
            "enabled": site.fx.rain.enabled,
            "density": site.fx.rain.density,
            "speed": site.fx.rain.speed,
            "tier_auto": site.fx.rain.tier_auto,
        },
        "flicker": {
            "enabled": site.fx.flicker.enabled,
            "welcome": site.fx.flicker.welcome,
        },
        "scanlines": {"enabled": site.fx.scanlines.enabled},
        "grain": {"enabled": site.fx.grain.enabled},
        "christmas": {
            "enabled": site.fx.christmas.enabled,
            "snow": {
                "enabled": site.fx.christmas.snow.enabled,
                "density": site.fx.christmas.snow.density,
                "speed": site.fx.christmas.snow.speed,
                "sway": site.fx.christmas.snow.sway,
                "tier_auto": site.fx.christmas.snow.tier_auto,
            },
            "santa_hat": {"enabled": site.fx.christmas.santa_hat.enabled},
            "snow_cap": {"enabled": site.fx.christmas.snow_cap.enabled},
            "lights": {"enabled": site.fx.christmas.lights.enabled},
        },
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from br_insight.render import build

    out = tmp_path_factory.mktemp("fx_build")
    build(REPO_ROOT, out)
    return out


def _render_base(**fx_overrides):
    site = SiteConfig.load(REPO_ROOT)
    if fx_overrides:
        site = replace(site, fx=_patched_fx(site.fx, **fx_overrides))
    from br_insight.render import render_template

    return render_template("base.html", site=site)


# ---------------------------------------------------------------------------
# Template-level: payload + presence-flag injection (base.html)
# ---------------------------------------------------------------------------

FX_ATTRS = ("data-fx-rain", "data-fx-scanlines", "data-fx-grain",
            "data-fx-flicker", "data-fx-welcome")


class TestBaseInjection:
    def test_payload_matches_siteconfig_round_trip(self):
        html = _render_base()
        blob = html.split("window.__FX__=", 1)[1].split("</script>", 1)[0]
        assert json.loads(blob.rstrip(";")) == _expected_fx_payload()

    def test_payload_is_compact_single_line(self):
        html = _render_base()
        assert re.search(r"<script>window\.__FX__=.+?</script>", html)

    @pytest.mark.parametrize("attr", FX_ATTRS)
    def test_presence_flags_emitted_when_enabled(self, attr):
        opening = re.search(r"<html[^>]*>", _render_base(christmas=False)).group(0)
        assert attr in opening

    def test_payload_omitted_when_master_disabled(self):
        html = _render_base(enabled=False)
        assert "__FX__" not in html

    @pytest.mark.parametrize(
        "override,dropped_attr",
        [
            ({"enabled": False}, FX_ATTRS),
            ({"rain": False}, ("data-fx-rain",)),
            ({"scanlines": False}, ("data-fx-scanlines",)),
            ({"grain": False}, ("data-fx-grain",)),
            ({"flicker": False}, ("data-fx-flicker", "data-fx-welcome")),
            ({"welcome": False}, ("data-fx-welcome",)),
        ],
    )
    def test_flags_dropped_when_effect_disabled(self, override, dropped_attr):
        opening = re.search(
            r"<html[^>]*>", _render_base(christmas=False, **override)
        ).group(0)
        for attr in dropped_attr:
            assert re.search(rf"{attr}(?![-\w])", opening) is None, attr
        for attr in FX_ATTRS:
            if attr not in dropped_attr:
                assert re.search(rf"{attr}(?![-\w])", opening), attr

    def test_welcome_flag_still_requires_full_chain(self):
        # flicker.welcome requested but flicker.enabled off -> neither attr
        opening = re.search(
            r"<html[^>]*>",
            _render_base(christmas=False, flicker=False, welcome=True),
        ).group(0)
        assert "data-fx-welcome" not in opening
        assert "data-fx-flicker" not in opening


CHRISTMAS_ATTRS = ("data-fx-snow", "data-fx-santa", "data-fx-snowcap",
                   "data-fx-lights")


def _opening(**overrides):
    return re.search(r"<html[^>]*>", _render_base(**overrides)).group(0)


def _has_flag(opening, attr):
    return re.search(rf"{attr}(?![-\w])", opening) is not None


class TestChristmasInjection:
    """Seasonal dressing on <html>: one YAML flip swaps rain for snow and
    bakes the holiday flags; flipping it back is exactly the rain site."""

    def test_christmas_flags_baked_when_enabled(self):
        opening = _opening(christmas=True)
        for attr in CHRISTMAS_ATTRS:
            assert _has_flag(opening, attr), attr

    def test_snow_replaces_rain_while_christmas_is_on(self):
        assert not _has_flag(_opening(christmas=True), "data-fx-rain")

    def test_rain_returns_when_christmas_is_turned_off(self):
        opening = _opening(christmas=False)
        assert _has_flag(opening, "data-fx-rain")
        for attr in CHRISTMAS_ATTRS:
            assert not _has_flag(opening, attr), attr

    @pytest.mark.parametrize(
        "override,dropped_attr",
        [
            ({"snow": False}, ("data-fx-snow",)),
            ({"santa_hat": False}, ("data-fx-santa",)),
            ({"snow_cap": False}, ("data-fx-snowcap",)),
            ({"lights": False}, ("data-fx-lights",)),
        ],
    )
    def test_each_christmas_effect_drops_alone(self, override, dropped_attr):
        opening = _opening(christmas=True, **override)
        for attr in dropped_attr:
            assert not _has_flag(opening, attr), attr
        for attr in CHRISTMAS_ATTRS:
            if attr not in dropped_attr:
                assert _has_flag(opening, attr), attr

    def test_christmas_flags_need_the_master_switch(self):
        opening = _opening(enabled=False, christmas=True)
        for attr in CHRISTMAS_ATTRS:
            assert not _has_flag(opening, attr), attr


class TestHeaderToggleVisibility:
    def test_atmosphere_button_present_by_default(self):
        assert "data-fx-toggle" in _render_base()

    def test_atmosphere_button_hidden_when_fx_disabled(self):
        assert "data-fx-toggle" not in _render_base(enabled=False)

    def test_atmosphere_button_hidden_when_atmosphere_toggle_off(self):
        site = SiteConfig.load(REPO_ROOT)
        site = replace(site, fx=replace(site.fx, atmosphere_toggle=False))
        from br_insight.render import render_template

        assert "data-fx-toggle" not in render_template("base.html", site=site)

    def test_atmosphere_button_wears_a_snowflake_while_christmas_is_on(self):
        html = _render_base(christmas=True)
        assert "❄" in html
        assert "💧" not in html

    def test_atmosphere_button_wears_a_droplet_once_christmas_is_off(self):
        html = _render_base(christmas=False)
        assert "💧" in html
        assert "❄" not in html


# ---------------------------------------------------------------------------
# Build integration: every page gains the payload + flags
# ---------------------------------------------------------------------------


class TestBuiltPagesCarryFx:
    def test_home_carries_payload_with_correct_values(self, built):
        text = (built / "index.html").read_text(encoding="utf-8")
        blob = text.split("window.__FX__=", 1)[1].split("</script>", 1)[0]
        payload = json.loads(blob.rstrip(";"))
        assert payload == _expected_fx_payload()
        assert payload["rain"]["density"] == 120
        assert payload["rain"]["speed"] == 1.0

    def test_article_page_carries_payload_and_flags(self, built):
        sample = next((built / "library").glob("*/index.html"))
        text = sample.read_text(encoding="utf-8")
        assert "window.__FX__=" in text
        opening = re.search(r"<html[^>]*>", text).group(0)
        assert "data-fx-welcome" in opening
        # Exactly one precipitation runs, whichever season the build is in.
        assert _has_flag(opening, "data-fx-rain") != _has_flag(opening, "data-fx-snow")

    def test_sitemap_feed_do_not_gain_fx_markup(self, built):
        sitemap = (built / "sitemap.xml").read_text(encoding="utf-8")
        feed = (built / "feed.xml").read_text(encoding="utf-8")
        assert "__FX__" not in sitemap
        assert "__FX__" not in feed


# ---------------------------------------------------------------------------
# Node subprocess harness (same pattern as test_reading_ux.py)
# ---------------------------------------------------------------------------

node = shutil.which("node")

pytestmark = pytest.mark.skipif(node is None, reason="node not available")


def _copy_modules(tmp_path_factory, *names):
    dest_dir = tmp_path_factory.mktemp("fx-js")
    uris = []
    for name in names:
        dest = dest_dir / f"{name.removesuffix('.js')}.mjs"
        shutil.copy(REPO_ROOT / "assets/js/modules" / name, dest)
        uris.append(dest.as_uri())
    return uris


def _copy_module_tree(tmp_path_factory, *names):
    """Copy modules under their real filenames so relative imports between
    them resolve (a bare ``.js`` file is an ES module only next to a
    package.json declaring ``"type": "module"``). Returns the URI of the
    first module."""
    dest_dir = tmp_path_factory.mktemp("fx-tree")
    (dest_dir / "package.json").write_text(
        '{"type": "module"}', encoding="utf-8"
    )
    for name in names:
        shutil.copy(REPO_ROOT / "assets/js/modules" / name, dest_dir / name)
    return (dest_dir / names[0]).as_uri()


def _run(script):
    proc = subprocess.run(
        [node, "--input-type=module", "--eval", script],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def _el_shim():
    return ('const mkEl = () => ({\n'
            '  attrs: {},\n'
            '  setAttribute(k, v) { this.attrs[k] = String(v); },\n'
            '  removeAttribute(k) { delete this.attrs[k]; },\n'
            '  hasAttribute(k) { return k in this.attrs; },\n'
            '});\n')


# Minimal DOM/Canvas stub shared by the rain, snow and fx.js init harnesses.
DOC_STUB = """
const rafQ = [];
const winStub = {
  innerWidth: 1280, innerHeight: 720, devicePixelRatio: 1,
  requestAnimationFrame(cb) { rafQ.push(cb); return rafQ.length; },
  cancelAnimationFrame() { rafQ.length = 0; },
  addEventListener() {}, removeEventListener() {},
  setTimeout() { return 0; }, clearTimeout() {},
};
const mkCtx = () => ({
  clearRects: 0, fillRects: 0, ops: [],
  clearRect() { this.clearRects += 1; this.ops.push("clearRect"); },
  fillRect() { this.fillRects += 1; this.ops.push("fillRect"); },
  setTransform() {}, lineCap: null,
  beginPath() {}, moveTo() {}, lineTo() {},
  stroke() { this.strokeCount = (this.strokeCount || 0) + 1;
    this.ops.push("stroke"); },
  drawImage() { this.drawImageCount = (this.drawImageCount || 0) + 1;
    this.ops.push("drawImage"); },
  globalAlpha: 1, lineWidth: 1, strokeStyle: null, fillStyle: null,
  globalCompositeOperation: "source-over",
  fill() {}, arc() {}, ellipse() {},
  createRadialGradient() { return { addColorStop() {} }; },
});
const canvases = [];
const mkCanvas = () => {
  const ctx = mkCtx();
  canvases.push(ctx);
  return {
    width: 0, height: 0, setAttribute() {},
    getContext() { return ctx; },
  };
};
const docStub = {
  defaultView: winStub,
  hidden: false,
  addEventListener() {}, removeEventListener() {},
  createElement(tag) {
    return tag === "canvas"
      ? mkCanvas()
      : { className: "", appendChild() {}, remove() {}, setAttribute() {} };
  },
  body: { appendChild() {} },
};
"""


# The exact __FX__ payload the build emits for the shipped defaults.
FULL_CONFIG = (
    '{"enabled":true,'
    '"rain":{"enabled":true,"density":120,"speed":1.0,"tier_auto":true},'
    '"flicker":{"enabled":true,"welcome":true},'
    '"scanlines":{"enabled":true},"grain":{"enabled":true}}'
)

RAIN_ONLY_CONFIG = (
    '{"enabled":true,'
    '"rain":{"enabled":true,"density":80,"speed":1.4,"tier_auto":false},'
    '"flicker":{"enabled":false,"welcome":false},'
    '"scanlines":{"enabled":false},"grain":{"enabled":false}}'
)

# The __FX__ payload the build emits while fx.christmas.enabled is true.
CHRISTMAS_CONFIG = (
    '{"enabled":true,'
    '"rain":{"enabled":true,"density":120,"speed":1.0,"tier_auto":true},'
    '"flicker":{"enabled":true,"welcome":true},'
    '"scanlines":{"enabled":true},"grain":{"enabled":true},'
    '"christmas":{"enabled":true,'
    '"snow":{"enabled":true,"density":90,"speed":1.0,"sway":1.0,"tier_auto":true},'
    '"santa_hat":{"enabled":true},"snow_cap":{"enabled":true},'
    '"lights":{"enabled":true}}}'
)

# Christmas on but the owner switched the snow itself off.
CHRISTMAS_NO_SNOW_CONFIG = CHRISTMAS_CONFIG.replace(
    '"snow":{"enabled":true,', '"snow":{"enabled":false,'
)


@pytest.fixture(scope="module")
def fx_uri(tmp_path_factory):
    return _copy_modules(tmp_path_factory, "fx.js")[0]


@pytest.fixture(scope="module")
def rain_uri(tmp_path_factory):
    return _copy_modules(tmp_path_factory, "rain.js")[0]


_FX_MATRIX_BODY = """
for (const [label, config, env] of CASES) {
  const resolved = resolve(config, env);
  const el = mkEl();
  // simulate the build-time attributes being present; applyFx owns them after
  for (const a of ['data-fx-rain','data-fx-scanlines','data-fx-grain',
                   'data-fx-flicker','data-fx-welcome','data-fx-snow',
                   'data-fx-santa','data-fx-snowcap','data-fx-lights']) el.setAttribute(a, '');
  applyFx(el, resolved);
  console.log(JSON.stringify({
    label,
    configured: resolved.configured,
    blanketOff: resolved.blanketOff,
    active: resolved.active,
    attrs: Object.keys(el.attrs).sort(),
  }));
}
"""


class TestFxGatingMatrix:
    """config (on/off/partial) x atmosphere toggle x reduced-motion."""

    CASES = [
        ("all_on", FULL_CONFIG, "atm"),
        ("atmosphere_off", FULL_CONFIG, "noatm"),
        ("reduced_motion", FULL_CONFIG, "reduced"),
        ("no_config", None, "atm"),
        ("rain_only", RAIN_ONLY_CONFIG, "atm"),
        ("christmas_on", CHRISTMAS_CONFIG, "atm"),
        ("christmas_no_snow", CHRISTMAS_NO_SNOW_CONFIG, "atm"),
        ("christmas_atmosphere_off", CHRISTMAS_CONFIG, "noatm"),
        ("christmas_reduced_motion", CHRISTMAS_CONFIG, "reduced"),
    ]

    OFF = {"rain": False, "snow": False, "scanlines": False, "grain": False,
           "flicker": False, "welcome": False, "santa": False,
           "snowcap": False, "lights": False}

    EXPECTED = {
        "all_on": {
            "configured": True,
            "blanketOff": False,
            "active": {"rain": True, "snow": False, "scanlines": True,
                       "grain": True, "flicker": True, "welcome": True,
                       "santa": False, "snowcap": False, "lights": False},
            "attrs": ["data-fx-flicker", "data-fx-grain", "data-fx-rain",
                      "data-fx-scanlines", "data-fx-welcome"],
        },
        "atmosphere_off": {
            "configured": True,
            "blanketOff": True,
            "active": OFF,
            "attrs": ["data-fx-off"],
        },
        "reduced_motion": {
            "configured": True,
            "blanketOff": True,
            "active": OFF,
            "attrs": ["data-fx-off"],
        },
        "no_config": {
            "configured": False,
            "blanketOff": True,
            "active": OFF,
            "attrs": [],
        },
        "rain_only": {
            "configured": True,
            "blanketOff": False,
            "active": {"rain": True, "snow": False, "scanlines": False,
                       "grain": False, "flicker": False, "welcome": False,
                       "santa": False, "snowcap": False, "lights": False},
            "attrs": ["data-fx-rain"],
        },
        # Christmas takes over the precipitation: snow runs, rain never
        # does, and the holiday details ride along.
        "christmas_on": {
            "configured": True,
            "blanketOff": False,
            "active": {"rain": False, "snow": True, "scanlines": True,
                       "grain": True, "flicker": True, "welcome": True,
                       "santa": True, "snowcap": True, "lights": True},
            "attrs": ["data-fx-flicker", "data-fx-grain", "data-fx-lights",
                      "data-fx-santa", "data-fx-scanlines", "data-fx-snow",
                      "data-fx-snowcap", "data-fx-welcome"],
        },
        # Snow switched off on its own: no precipitation at all — the rain
        # must not come back behind the owner's back.
        "christmas_no_snow": {
            "configured": True,
            "blanketOff": False,
            "active": {"rain": False, "snow": False, "scanlines": True,
                       "grain": True, "flicker": True, "welcome": True,
                       "santa": True, "snowcap": True, "lights": True},
            "attrs": ["data-fx-flicker", "data-fx-grain", "data-fx-lights",
                      "data-fx-santa", "data-fx-scanlines", "data-fx-snowcap",
                      "data-fx-welcome"],
        },
        "christmas_atmosphere_off": {
            "configured": True,
            "blanketOff": True,
            "active": OFF,
            "attrs": ["data-fx-off"],
        },
        "christmas_reduced_motion": {
            "configured": True,
            "blanketOff": True,
            "active": OFF,
            "attrs": ["data-fx-off"],
        },
    }

    def test_matrix(self, fx_uri):
        envs = json.dumps([
            {"atmosphere": True, "reduced": False},
            {"atmosphere": False, "reduced": False},
            {"atmosphere": True, "reduced": True},
        ])
        cases = [
            f'["{label}", "{cfg}", "{env_ix}"]'
            for label, cfg, env_ix in [
                ("all_on", "full", 0),
                ("atmosphere_off", "full", 1),
                ("reduced_motion", "full", 2),
                ("no_config", "none", 0),
                ("rain_only", "rainOnly", 0),
                ("christmas_on", "xmas", 0),
                ("christmas_no_snow", "xmasNoSnow", 0),
                ("christmas_atmosphere_off", "xmas", 1),
                ("christmas_reduced_motion", "xmas", 2),
            ]
        ]
        script = "\n".join([
            f'import {{ resolve, applyFx }} from "{fx_uri}";',
            _el_shim(),
            f'const CONFIGS = {{full: {FULL_CONFIG},'
            f' rainOnly: {RAIN_ONLY_CONFIG}, none: null,'
            f' xmas: {CHRISTMAS_CONFIG},'
            f' xmasNoSnow: {CHRISTMAS_NO_SNOW_CONFIG}}};',
            f"const ENVS = {envs};",
            "const CASES = [\n  "
            + ",\n  ".join(cases) + "\n];",
            "const lookup = ([label, cfgKey, envIx]) =>"
            " [label, CONFIGS[cfgKey], ENVS[envIx]];",
            _FX_MATRIX_BODY.replace("of CASES", "of CASES.map(lookup)")
            .replace("[label, config, env]", "[label, config, env]"),
        ])
        rows = {row["label"]: row for row in map(json.loads, _run(script).splitlines())}
        assert set(rows) == {case[0] for case in self.CASES}
        for label, _, _ in self.CASES:
            expected = self.EXPECTED[label]
            assert rows[label]["configured"] == expected["configured"], label
            assert rows[label]["blanketOff"] == expected["blanketOff"], label
            assert rows[label]["active"] == expected["active"], label
            assert rows[label]["attrs"] == expected["attrs"], label


class TestFxPersistenceHelpers:
    def test_atmosphere_pref_round_trip_default_on(self, fx_uri):
        out = _run(
            f'import {{ loadPref, savePref }} from "{fx_uri}";\n'
            "const store = new Map();\n"
            "const shim = { getItem: (k) => store.has(k) ? store.get(k) : null,"
            " setItem: (k, v) => store.set(k, String(v)) };\n"
            "const unset = loadPref(shim);\n"
            "savePref(shim, false);\n"
            "const off = loadPref(shim);\n"
            "savePref(shim, true);\n"
            "const on = loadPref(shim);\n"
            "console.log(JSON.stringify({ unset, off, on }));\n"
        )
        assert json.loads(out) == {"unset": True, "off": False, "on": True}

    def test_atmosphere_pref_tolerates_broken_storage(self, fx_uri):
        out = _run(
            f'import {{ loadPref, savePref }} from "{fx_uri}";\n'
            "const throwingSave = { getItem: () => null,"
            " setItem() { throw new Error('blocked'); } };\n"
            "savePref(throwingSave, false);\n"
            "console.log(JSON.stringify([\n"
            "  loadPref(throwingSave),\n"
            "  loadPref(null),\n"
            "]));\n"
        )
        assert json.loads(out) == [True, True]


class TestFxInitGuards:
    def test_init_without_config_is_a_noop_not_a_crash(self, fx_uri):
        out = _run(
            f'import {{ init }} from "{fx_uri}";\n'
            + _el_shim()
            + """
// Minimal document stub: no __FX__, no toggle, no matchMedia, no observer.
globalThis.document = {
  documentElement: mkEl(),
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {},
  defaultView: {},
};
init(document);
console.log(JSON.stringify(Object.keys(document.documentElement.attrs)));
"""
        )
        # No config -> data-fx-off must NOT appear; nothing gets written.
        assert json.loads(out) == []

    def test_init_binds_and_syncs_every_fx_toggle(self, fx_uri):
        """Header + in-menu duplicate atmosphere buttons must ALL receive the
        click binding and stay aria-pressed in lockstep."""
        out = _run(
            f'import {{ init }} from "{fx_uri}";\n'
            + _el_shim()
            + """
const mkBtn = () => Object.assign(mkEl(), {
  handlers: [],
  addEventListener(type, fn) { this.handlers.push([type, fn]); },
});
const btns = [mkBtn(), mkBtn()];
const store = new Map();
globalThis.document = {
  documentElement: mkEl(),
  querySelector: () => null,
  querySelectorAll: (sel) => (sel === '[data-fx-toggle]' ? btns : []),
  addEventListener() {},
  defaultView: {
    __FX__: """ + RAIN_ONLY_CONFIG + """,
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
    },
  },
};
init(document);
const bound = btns.map((b) => b.handlers.filter(([t]) => t === 'click').length);
const initial = btns.map((b) => b.attrs['aria-pressed']);
// Toggle through the FIRST button only; both must flip in lockstep.
for (const [, fn] of btns[0].handlers.filter(([t]) => t === 'click')) fn();
const afterToggle = btns.map((b) => b.attrs['aria-pressed']);
console.log(JSON.stringify({ bound, initial, afterToggle }));
"""
        )
        data = json.loads(out)
        assert data["bound"] == [1, 1]
        assert data["initial"] == ["true", "true"]
        assert data["afterToggle"] == ["false", "false"]


@pytest.fixture(scope="module")
def fx_tree_uri(tmp_path_factory):
    # fx.js dynamically imports ./rain.js or ./snow.js, so all three travel
    # together under their real filenames.
    return _copy_module_tree(tmp_path_factory, "fx.js", "rain.js", "snow.js")


class TestFxInitPrecipitation:
    """init() wires the resolved gating to the right precipitation module:
    snow while christmas is on, rain otherwise, and nothing while the
    visitor has the atmosphere switched off."""

    DOC = DOC_STUB + """
const body = { children: [], appendChild(el) { this.children.push(el); } };
docStub.body = body;
const mk = docStub.createElement;
docStub.createElement = (tag) => {
  const el = mk(tag);
  if (tag !== "canvas") {
    el.remove = () => { body.children = body.children.filter((c) => c !== el); };
  }
  return el;
};
const btns = [];
for (let i = 0; i < 2; i += 1) {
  btns.push(Object.assign(mkEl(), {
    handlers: [],
    addEventListener(type, fn) { this.handlers.push([type, fn]); },
  }));
}
docStub.documentElement = mkEl();
docStub.querySelector = () => null;
docStub.querySelectorAll = (sel) => (sel === "[data-fx-toggle]" ? btns : []);
const store = new Map();
winStub.matchMedia = () => ({ matches: false, addEventListener() {} });
winStub.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
};
const shells = () => body.children
  .map((c) => c.className)
  .filter((cls) => /fx-layer--(rain|snow)/.test(cls));
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));
const clickAtmosphere = async () => {
  for (const [, fn] of btns[0].handlers.filter(([t]) => t === "click")) fn();
  await settle();
};
"""

    def _run_init(self, fx_tree_uri, config, actions="", report="shells: shells()"):
        return _run(
            f'import {{ init }} from "{fx_tree_uri}";\n'
            + _el_shim()
            + self.DOC
            + f"winStub.__FX__ = {config};\n"
            + "init(docStub);\n"
            + "await settle();\n"
            + actions
            + f"console.log(JSON.stringify({{ {report} }}));\n"
        )

    def test_christmas_config_mounts_the_snow_layer(self, fx_tree_uri):
        data = json.loads(self._run_init(fx_tree_uri, CHRISTMAS_CONFIG))
        assert data["shells"] == ["fx-layer fx-layer--snow"]

    def test_plain_config_mounts_the_rain_layer(self, fx_tree_uri):
        data = json.loads(self._run_init(fx_tree_uri, FULL_CONFIG))
        assert data["shells"] == ["fx-layer fx-layer--rain"]

    def test_atmosphere_toggle_stops_and_restarts_the_snow(self, fx_tree_uri):
        out = self._run_init(
            fx_tree_uri, CHRISTMAS_CONFIG,
            actions="await clickAtmosphere();\n"
                    "const afterOff = shells();\n"
                    "await clickAtmosphere();\n"
                    "const afterOn = shells();\n",
            report="afterOff, afterOn",
        )
        data = json.loads(out)
        assert data["afterOff"] == []
        assert data["afterOn"] == ["fx-layer fx-layer--snow"]

class TestRainHelpers:
    def test_drop_count_scales_with_viewport_and_clamps(self, rain_uri):
        out = _run(
            f'import {{ dropsForWidth }} from "{rain_uri}";\n'
            "console.log(JSON.stringify([\n"
            "  dropsForWidth(120, 1920),\n"   # wide viewport: full density
            "  dropsForWidth(120, 1280),\n"   # reference width: full density
            "  dropsForWidth(120, 640),\n"    # half viewport: half density
            "  dropsForWidth(120, 320),\n"    # tiny viewport: clamped scale
            "  dropsForWidth(80, 160)\n"      # tiny viewport keeps >= 32 drops
            "]));\n"
        )
        assert json.loads(out) == [120, 120, 60, 48, 32]

    def test_split_drops_partitions_density(self, rain_uri):
        """Depth split: far+near sum to the total, near gets the majority,
        and tiny totals still give both layers at least one drop."""
        out = _run(
            f'import {{ splitDrops }} from "{rain_uri}";\n'
            "console.log(JSON.stringify([\n"
            "  splitDrops(120),\n"
            "  splitDrops(60),\n"
            "  splitDrops(8),\n"
            "  splitDrops(1),\n"
            "]));\n"
        )
        results = json.loads(out)
        for far, near in results:
            assert far >= 1 and near >= 1
        # Deterministic 60/40-ish split (near majority, rounding stable).
        assert results[0] == [48, 72]
        assert results[1] == [24, 36]
        assert results[2] == [3, 5]
        assert results[3] == [1, 1]

    def test_downgrade_tiers_halve_density_to_floor(self, rain_uri):
        out = _run(
            f'import {{ downgradeTier }} from "{rain_uri}";\n'
            "console.log(JSON.stringify([\n"
            "  downgradeTier(120), downgradeTier(60), downgradeTier(30),\n"
            "  downgradeTier(10), downgradeTier(10)\n"
            "]));\n"
        )
        values = json.loads(out)
        assert values[:3] == [60, 30, 15]
        assert values[3] == values[4]  # floored: further halving is capped

    def test_watchdog_verdict_ladder(self, rain_uri):
        out = _run(
            f'import {{ watchdogVerdict, FRAME_BUDGET_MS }} from "{rain_uri}";\n'
            "if (FRAME_BUDGET_MS !== 24) throw new Error('budget drifted');\n"
            "console.log(JSON.stringify([\n"
            "  watchdogVerdict(16, 0),\n"     # healthy frame
            "  watchdogVerdict(24, 0),\n"     # budget edge stays healthy
            "  watchdogVerdict(24.01, 0),\n"  # over budget on tier 0 -> tier down
            "  watchdogVerdict(40, 1),\n"     # still slow after downgrade -> pause
            "]));\n"
        )
        assert json.loads(out) == ["hold", "hold", "downgrade", "pause"]

    def test_module_never_touches_dom_on_import(self, rain_uri):
        # Importing rain.js with no DOM at all must not explode.
        out = _run(
            f'import * as rain from "{rain_uri}";\n'
            "console.log(typeof rain.createRain);\n"
        )
        assert out == "function"


class TestRainPaintLoop:
    """createRain frame loop against a DOM stub: every rAF frame must run
    without throwing, and paint() must stay bounded by the two rain
    planes (regression: when the glass canvas joined the ctxs loop,
    paint() indexed a third layers entry and threw every frame)."""

    def test_frames_run_without_throw_two_planes(self, rain_uri):
        # Regression for the "drops is not iterable" console storm: the
        # ctxs/plane loops and the layers array must stay in lockstep.
        # Both rain planes must paint every pass without throwing.
        out = _run(
            f'import {{ createRain }} from "{rain_uri}";\n'
            + DOC_STUB
            + """
const rain = createRain(docStub, { density: 50, speed: 1, tierAuto: false });
let t = 0;
for (let i = 0; i < 60; i += 1) {
  t += 20;
  const cbs = rafQ.splice(0, rafQ.length);
  if (!cbs.length) break;
  for (const cb of cbs) cb(t);
}
console.log(JSON.stringify({
  canvasCount: canvases.length,
  farStrokes: canvases[0].strokeCount,
  nearStrokes: canvases[1].strokeCount,
}));
"""
        )
        data = json.loads(out)
        assert data["canvasCount"] == 2, "only the far/near planes ship"
        assert data["farStrokes"] > 0, "far plane must paint"
        assert data["nearStrokes"] > 0, "near plane must paint"


@pytest.fixture(scope="module")
def snow_uri(tmp_path_factory):
    # snow.js borrows the precipitation helpers from rain.js, so the two
    # travel together under their real filenames.
    return _copy_module_tree(tmp_path_factory, "snow.js", "rain.js")


class TestSnowHelpers:
    def test_sway_is_a_sine_bounded_by_amplitude(self, snow_uri):
        out = _run(
            f'import {{ swayOffset }} from "{snow_uri}";\n'
            "const flake = { phase: 0, swayAmp: 12, swayFreq: 0.5 };\n"
            "const quarterPeriod = Math.PI / 2 / 0.5;\n"
            "let max = 0;\n"
            "for (let t = 0; t < 40; t += 0.05) {"
            " max = Math.max(max, Math.abs(swayOffset(flake, t))); }\n"
            "console.log(JSON.stringify({\n"
            "  rest: swayOffset(flake, 0),\n"
            "  peak: swayOffset(flake, quarterPeriod),\n"
            "  max,\n"
            "}));\n"
        )
        data = json.loads(out)
        assert data["rest"] == 0
        assert data["peak"] == pytest.approx(12)
        assert data["max"] <= 12

    def test_module_never_touches_dom_on_import(self, snow_uri):
        out = _run(
            f'import * as snow from "{snow_uri}";\n'
            "console.log(typeof snow.createSnow);\n"
        )
        assert out == "function"


class TestSnowPaintLoop:
    """createSnow against the DOM stub: a single snow shell with the two
    depth planes, flakes painted on both every pass, and stop() detaching
    the shell from the document."""

    def test_frames_paint_both_planes_and_stop_detaches_shell(self, snow_uri):
        out = _run(
            f'import {{ createSnow }} from "{snow_uri}";\n'
            + DOC_STUB
            + """
const body = { children: [], appendChild(el) { this.children.push(el); } };
docStub.body = body;
const created = [];
const mk = docStub.createElement;
docStub.createElement = (tag) => {
  const el = mk(tag);
  created.push(el);
  if (tag !== "canvas") {
    el.remove = () => { body.children = body.children.filter((c) => c !== el); };
  }
  return el;
};
const snow = createSnow(docStub, { density: 50, speed: 1, tierAuto: false });
const mounted = body.children.map((c) => c.className);
let t = 0;
for (let i = 0; i < 60; i += 1) {
  t += 20;
  const cbs = rafQ.splice(0, rafQ.length);
  if (!cbs.length) break;
  for (const cb of cbs) cb(t);
}
const planeIds = created.filter((el) => el.id).map((el) => el.id);
const painted = canvases.map((c) => c.drawImageCount || 0);
snow.stop();
console.log(JSON.stringify({ mounted, afterStop: body.children.length,
  planeIds, painted }));
"""
        )
        data = json.loads(out)
        assert data["mounted"] == ["fx-layer fx-layer--snow"]
        assert data["afterStop"] == 0
        assert data["planeIds"] == ["fx-snow--far", "fx-snow--near"]
        assert all(n > 0 for n in data["painted"][:2]), \
            "both snow planes must paint flakes every pass"


# ---------------------------------------------------------------------------
# Size budget: rain.js + snow.js + fx.js <= 10 KB gzipped combined
# ---------------------------------------------------------------------------


class TestSizeBudget:
    def test_new_js_within_budget(self):
        import gzip

        total = 0
        for name in ("rain.js", "snow.js", "fx.js"):
            raw = (REPO_ROOT / "assets/js/modules" / name).read_bytes()
            gz = len(gzip.compress(raw))
            total += gz
            print(f"{name}: raw={len(raw)}B gz={gz}B")
        assert total <= 10 * 1024
