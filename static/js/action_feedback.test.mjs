import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("./action_feedback.js", import.meta.url), "utf8");

function loadScript({ online = true } = {}) {
  const listeners = new Map();
  const banner = { hidden: true };
  const submitButton = { disabled: false, dataset: {} };
  const hiddenInputs = [];
  const form = {
    dataset: {},
    matches: (selector) => selector === "form[data-lock-submit]",
    setAttribute: () => {},
    removeAttribute: () => {},
    append: (input) => hiddenInputs.push(input),
    querySelectorAll: (selector) => {
      if (selector === 'button[type="submit"], input[type="submit"]') {
        return [submitButton];
      }
      if (selector === "[data-submit-lock-value]") {
        return hiddenInputs.filter((input) => !input.removed);
      }
      if (selector === "[data-submit-lock-was-disabled]") {
        return submitButton.dataset.submitLockWasDisabled === undefined
          ? []
          : [submitButton];
      }
      return [];
    },
  };
  const document = {
    addEventListener: (type, handler) => listeners.set(type, handler),
    querySelector: (selector) =>
      selector === "[data-connection-status]" ? banner : null,
    querySelectorAll: (selector) =>
      selector === 'form[data-lock-submit][data-submitting="true"]' &&
      form.dataset.submitting === "true"
        ? [form]
        : [],
    createElement: () => {
      const input = {
        dataset: {},
        remove: () => {
          input.removed = true;
        },
      };
      return input;
    },
  };
  const navigator = { onLine: online };
  const window = {
    addEventListener: (type, handler) => listeners.set(type, handler),
  };
  vm.runInNewContext(SOURCE, { document, navigator, window });

  return {
    banner,
    document,
    form,
    hiddenInputs,
    listeners,
    navigator,
    submitButton,
    window,
  };
}

describe("action feedback", () => {
  it("shows a connection warning only when the browser reports offline", () => {
    const state = loadScript({ online: false });
    assert.equal(state.banner.hidden, false);

    state.navigator.onLine = true;
    state.listeners.get("online")();
    assert.equal(state.banner.hidden, true);

    state.navigator.onLine = false;
    state.listeners.get("offline")();
    assert.equal(state.banner.hidden, false);
  });

  it("locks a form once while preserving the named submit button value", () => {
    const state = loadScript();
    const submit = state.listeners.get("submit");
    const event = {
      defaultPrevented: false,
      preventDefault: () => {
        event.defaultPrevented = true;
      },
      target: state.form,
      submitter: { name: "action", value: "approve" },
    };

    submit(event);
    const duplicateEvent = {
      ...event,
      defaultPrevented: false,
      preventDefault: () => {
        duplicateEvent.defaultPrevented = true;
      },
    };
    submit(duplicateEvent);

    assert.equal(state.form.dataset.submitting, "true");
    assert.equal(state.submitButton.disabled, true);
    assert.equal(state.submitButton.dataset.submitLockWasDisabled, "false");
    assert.equal(state.hiddenInputs.length, 1);
    assert.equal(state.hiddenInputs[0].name, "action");
    assert.equal(state.hiddenInputs[0].value, "approve");
    assert.equal(duplicateEvent.defaultPrevented, true);

    state.listeners.get("pageshow")();
    assert.equal(state.form.dataset.submitting, undefined);
    assert.equal(state.submitButton.disabled, false);
    assert.equal(state.hiddenInputs[0].removed, true);
  });
});
