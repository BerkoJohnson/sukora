/**
 * Regression guard: htmx must boot on older iOS WebKit (iOS 15.x, e.g. iPhone 7 / 7 Plus).
 *
 * htmx 4's constructor injects indicator CSS via `new CSSStyleSheet()` +
 * `document.adoptedStyleSheets`, which throws on WebKit < 16.4 (every iOS browser,
 * including Chrome and Firefox, uses WebKit). The throw aborts htmx initialisation,
 * so all hx-* behaviour (notably the global student search) silently dies.
 *
 * Templates that load htmx must therefore ship
 *   <meta name="htmx-config" content='{"includeIndicatorCSS": false}'>
 * BEFORE the htmx <script>, and provide their own `.htmx-indicator` CSS when needed.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const TEMPLATES_LOADING_HTMX = ['templates/base.html', 'templates/registration/login.html'];
const CONFIG_META = /<meta\s+name="htmx-config"\s+content='([^']+)'\s*>/;

for (const path of TEMPLATES_LOADING_HTMX) {
  test(`${path} disables htmx constructable-stylesheet injection before loading htmx`, () => {
    const html = readFileSync(path, 'utf8');
    const meta = html.match(CONFIG_META);
    assert.ok(meta, 'htmx-config meta tag is missing');
    assert.equal(JSON.parse(meta[1]).includeIndicatorCSS, false);

    const scriptIndex = html.indexOf("js/htmx.min.js");
    assert.ok(scriptIndex > -1, 'htmx script tag not found');
    assert.ok(meta.index < scriptIndex, 'htmx-config meta must precede the htmx script');
  });
}

test('base.html provides its own htmx indicator CSS', () => {
  const html = readFileSync('templates/base.html', 'utf8');
  assert.match(html, /\.htmx-indicator\s*\{\s*display:\s*none;/);
  assert.match(html, /\.htmx-request \.htmx-indicator/);
});

test('bundled htmx still honours includeIndicatorCSS via the meta config', () => {
  const js = readFileSync('static/js/htmx.min.js', 'utf8');
  // Config is read from <meta name="htmx-config"> and the stylesheet code is gated on it.
  assert.ok(js.includes('meta[name="htmx-config"]'));
  assert.ok(js.includes('!1!==this.config.includeIndicatorCSS'));
});
