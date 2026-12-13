import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("./exeat_approvals.js", import.meta.url), "utf8");

function loadScript() {
  const listeners = new Map();
  const button = {
    disabled: false,
    style: { cursor: "", opacity: "" },
  };
  const form = {
    elements: [],
    querySelector: () => button,
  };
  const document = {
    addEventListener: (type, handler) => {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(handler);
    },
    getElementById: (id) => {
      if (id === "bulk-approve-form") return form;
      if (id === "bulk-approve-submit") return button;
      return null;
    },
  };
  vm.runInNewContext(SOURCE, { document, Array });

  return {
    button,
    form,
    dispatch: (type, event = {}) => {
      for (const handler of listeners.get(type) ?? []) handler(event);
    },
  };
}

describe("exeat bulk approval selection", () => {
  it("starts disabled when no pending exeats are selected", () => {
    const { button } = loadScript();

    assert.equal(button.disabled, true);
    assert.equal(button.style.opacity, "0.55");
    assert.equal(button.style.cursor, "not-allowed");
  });

  it("enables for a selection and disables after the last selection is cleared", () => {
    const { button, form, dispatch } = loadScript();
    const checkbox = { name: "exeat_ids", checked: false, form };
    form.elements = [checkbox];

    checkbox.checked = true;
    dispatch("change", { target: checkbox });
    assert.equal(button.disabled, false);

    checkbox.checked = false;
    dispatch("change", { target: checkbox });
    assert.equal(button.disabled, true);
  });

  it("recalculates selection after HTMX replaces the pending exeat cards", () => {
    const { button, form, dispatch } = loadScript();
    const selectedCheckbox = { name: "exeat_ids", checked: true, form };
    form.elements = [selectedCheckbox];
    dispatch("change", { target: selectedCheckbox });
    assert.equal(button.disabled, false);

    form.elements = [{ name: "exeat_ids", checked: false, form }];
    dispatch("htmx:afterSettle");

    assert.equal(button.disabled, true);
  });

});
