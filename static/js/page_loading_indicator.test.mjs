import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(
  new URL("./page_loading_indicator.js", import.meta.url),
  "utf8",
);

function loadScript({ readyState = "loading" } = {}) {
  const documentListeners = new Map();
  const windowListeners = new Map();
  const classes = new Set(["is-active"]);
  const indicator = {
    classList: {
      add: (value) => classes.add(value),
      contains: (value) => classes.has(value),
      remove: (value) => classes.delete(value),
      toggle: (value, force) => {
        if (force) {
          classes.add(value);
        } else {
          classes.delete(value);
        }
      },
    },
  };
  const document = {
    readyState,
    addEventListener: (type, listener) => documentListeners.set(type, listener),
    querySelector: (selector) =>
      selector === "[data-page-loading-indicator]" ? indicator : null,
  };
  const window = {
    addEventListener: (type, listener) => windowListeners.set(type, listener),
  };

  vm.runInNewContext(SOURCE, { document, window });

  return {
    isActive: () => classes.has("is-active"),
    documentListeners,
    windowListeners,
  };
}

it("shows during document loading and hides when the page loads", () => {
  const state = loadScript();
  assert.equal(state.isActive(), true);

  state.windowListeners.get("load")();
  assert.equal(state.isActive(), false);
});

it("shows for HTMX requests and hides after the request completes", () => {
  const state = loadScript({ readyState: "complete" });
  const beforeRequest = state.documentListeners.get("htmx:beforeRequest");
  const afterRequest = state.documentListeners.get("htmx:afterRequest");

  assert.equal(state.isActive(), false);
  beforeRequest();
  assert.equal(state.isActive(), true);
  afterRequest();
  assert.equal(state.isActive(), false);
});

it("stays visible until all overlapping HTMX requests finish", () => {
  const state = loadScript({ readyState: "complete" });
  const beforeRequest = state.documentListeners.get("htmx:beforeRequest");
  const afterRequest = state.documentListeners.get("htmx:afterRequest");

  beforeRequest();
  beforeRequest();
  afterRequest();
  assert.equal(state.isActive(), true);

  afterRequest();
  assert.equal(state.isActive(), false);
});

it("hides after restoring the page from the back-forward cache", () => {
  const state = loadScript();
  state.documentListeners.get("htmx:beforeRequest")();
  state.windowListeners.get("pageshow")();

  assert.equal(state.isActive(), false);
});
