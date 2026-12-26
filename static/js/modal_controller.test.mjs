import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("./modal_controller.js", import.meta.url), "utf8");

function createDialog(id, dataset = {}, forms = [], rect = { width: 420, height: 240 }) {
  const listeners = new Map();
  const children = [];
  return {
    id,
    nodeName: "DIALOG",
    dataset,
    style: {},
    open: false,
    showCalls: 0,
    showModalCalls: 0,
    _children: children,
    show() {
      this.open = true;
      this.showCalls += 1;
    },
    showModal() {
      this.open = true;
      this.showModalCalls += 1;
    },
    close() {
      this.open = false;
    },
    setAttribute(name, value) {
      if (name === "data-modal-anchored") this.dataset.modalAnchored = value;
    },
    removeAttribute(name) {
      if (name === "data-modal-anchored") delete this.dataset.modalAnchored;
    },
    hasAttribute(name) {
      return Object.prototype.hasOwnProperty.call(
        this.dataset,
        name.replace(/^data-modal-/, "").replace(/-([a-z])/g, (_, letter) => letter.toUpperCase()),
      );
    },
    getBoundingClientRect() {
      return rect;
    },
    contains(target) {
      return target === this || children.includes(target);
    },
    querySelectorAll(selector) {
      return selector === "form" ? forms : [];
    },
    addEventListener(type, handler) {
      listeners.set(type, handler);
    },
  };
}

function loadController(dialogs, confirmResult = true, envOptions = {}) {
  const listeners = new Map();
  const reload = { called: false };
  const document = {
    readyState: "complete",
    documentElement: {
      dataset: {
        modalPositionMode: envOptions.modalPositionMode ?? "popover",
      },
    },
    addEventListener(type, handler) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(handler);
    },
    getElementById(id) {
      return dialogs.find((dialog) => dialog.id === id) || null;
    },
    querySelectorAll(selector) {
      if (selector === "dialog[data-modal-close-on-event]") {
        return dialogs.filter((dialog) => dialog.dataset.modalCloseOnEvent);
      }
      if (selector === "dialog[data-modal-auto-open]") {
        return dialogs.filter((dialog) => dialog.dataset.modalAutoOpen !== undefined);
      }
      if (selector === "dialog[data-modal-open-on-swap]") {
        return dialogs.filter((dialog) => dialog.dataset.modalOpenOnSwap);
      }
      if (selector === "dialog[open]") return dialogs.filter((dialog) => dialog.open);
      return [];
    },
  };
  const window = {
    innerWidth: envOptions.innerWidth ?? 1280,
    innerHeight: envOptions.innerHeight ?? 800,
    addEventListener() {},
    confirm: () => confirmResult,
    requestAnimationFrame(callback) {
      callback();
    },
    location: {
      reload() {
        reload.called = true;
      },
    },
  };
  vm.runInNewContext(SOURCE, {
    document, window, console, Array, Object, Boolean, queueMicrotask,
  });

  return {
    controller: window.ModalController,
    document,
    window,
    reload,
    dispatch(type, event = {}) {
      const dispatchedEvent = { ...event, type };
      for (const handler of listeners.get(type) || []) handler(dispatchedEvent);
    },
    // A real click runs pending microtasks after every listener; a scripted
    // click() does not. The page's own handler runs between the controller's
    // capture and bubble listeners.
    async realClick(target, pageHandler = () => {}) {
      const event = { target, type: "click" };
      const [capture, ...rest] = listeners.get("click");
      for (const handler of [capture, pageHandler, ...rest]) {
        handler(event);
        await Promise.resolve();
      }
    },
  };
}

describe("shared modal controller", () => {
  it("uses the same API to open and close a native dialog", () => {
    const dialog = createDialog("incident-dialog");
    const { controller } = loadController([dialog]);

    controller.open("incident-dialog");
    assert.equal(dialog.open, true);

    controller.close(dialog);
    assert.equal(dialog.open, false);
  });

  it("uses delegated controls for opening and closing dialogs", () => {
    const dialog = createDialog("incident-dialog");
    const { dispatch } = loadController([dialog]);
    const openButton = {
      dataset: { modalOpen: dialog.id },
      closest(selector) {
        return selector === "[data-modal-open]" ? this : null;
      },
    };
    const closeButton = {
      dataset: { modalClose: "" },
      closest(selector) {
        if (selector === "[data-modal-close], [data-close-config-modal]") return this;
        if (selector === "dialog") return dialog;
        return null;
      },
    };

    dispatch("click", { target: openButton });
    assert.equal(dialog.open, true);

    dispatch("click", { target: closeButton });
    assert.equal(dialog.open, false);
  });

  it("keeps a dirty dialog open when the shared close confirmation is declined", () => {
    const form = { dataset: { dirty: "true" } };
    const dialog = createDialog("config-dialog", {}, [form]);
    const { controller } = loadController([dialog], false);
    dialog.open = true;

    controller.close(dialog);

    assert.equal(dialog.open, true);
    assert.equal(form.dataset.dirty, "true");
  });

  it("closes the investigation dialog immediately on the save event, then refreshes", () => {
    const dialog = createDialog("incident-dialog", {
      modalCloseOnEvent: "incidentSaved",
      modalReloadOnEvent: "incidentSaved",
    });
    const { dispatch, reload } = loadController([dialog]);
    dialog.open = true;

    dispatch("incidentSaved");

    assert.equal(dialog.open, false);
    assert.equal(reload.called, true);
  });

  it("opens a dynamic dialog only after its content target has swapped", () => {
    const dialog = createDialog("incident-dialog", {
      modalOpenOnSwap: "#incident-modal-content",
    });
    const { dispatch } = loadController([dialog]);
    const target = {
      matches: (selector) => selector === "#incident-modal-content",
      closest: () => null,
    };

    dispatch("htmx:afterSwap", { detail: { target } });

    assert.equal(dialog.open, true);
  });

  it("opens a dynamic dialog on htmx 4 htmx:after:swap with string ctx.target", () => {
    const dialog = createDialog("incident-dialog", {
      modalOpenOnSwap: "#incident-modal-content",
    });
    const { dispatch } = loadController([dialog]);

    dispatch("htmx:after:swap", {
      detail: { ctx: { target: "#other-target" } },
    });
    assert.equal(dialog.open, false);

    dispatch("htmx:after:swap", {
      detail: { ctx: { target: "#incident-modal-content" } },
    });
    assert.equal(dialog.open, true);
  });

  it("opens compact dialogs as clamped anchored popovers in popover mode and dismisses on outside click or Escape", () => {
    const dialog = createDialog("modal-parallel-group", { modalCompact: "" }, [], { width: 420, height: 240 });
    const insideInput = { closest: () => null };
    dialog._children.push(insideInput);
    const outsideEl = { closest: () => null };
    const anchorBtn = {
      dataset: { modalOpen: dialog.id },
      closest(selector) {
        return selector === "[data-modal-open]" ? this : null;
      },
      getBoundingClientRect() {
        return { left: 1080, right: 1200, top: 680, bottom: 716 };
      },
    };
    const { dispatch } = loadController([dialog], true, {
      modalPositionMode: "popover",
      innerWidth: 1280,
      innerHeight: 800,
    });

    dispatch("click", { target: anchorBtn });
    assert.equal(dialog.open, true);
    assert.equal(dialog.showCalls, 1);
    assert.equal(dialog.showModalCalls, 0);
    assert.equal(dialog.dataset.modalAnchored, "true");
    // Right-aligned to anchorBtn.right (1200 - 420 = 780) and flipped above anchorBtn.top (680 - 8 - 240 = 432)
    assert.equal(dialog.style.left, "780px");
    assert.equal(dialog.style.top, "432px");

    // Clicking inside does not dismiss
    dispatch("click", { target: insideInput });
    assert.equal(dialog.open, true);

    // Clicking outside dismisses and cleans up anchored state
    dispatch("click", { target: outsideEl });
    assert.equal(dialog.open, false);
    assert.equal(dialog.dataset.modalAnchored, undefined);
    assert.equal(dialog.style.left, "");
    assert.equal(dialog.style.top, "");

    // Re-open and dismiss with Escape
    dispatch("click", { target: anchorBtn });
    assert.equal(dialog.open, true);
    let prevented = false;
    dispatch("keydown", { key: "Escape", preventDefault() { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(dialog.open, false);
  });

  it("keeps a popover open after the real click whose page handler opened it", async () => {
    const dialog = createDialog("modal-classgroup", { modalCompact: "", compact: "" });
    const { controller, realClick } = loadController([dialog]);
    const button = {
      closest: (selector) => (selector.startsWith("button") ? button : null),
      getBoundingClientRect: () => ({ top: 40, bottom: 70, left: 100, right: 160, width: 60, height: 30 }),
    };
    const elsewhere = { closest: () => null };

    await realClick(button, () => controller.open(dialog.id, { anchor: button }));
    assert.equal(dialog.showCalls, 1);
    assert.equal(dialog.open, true);

    await realClick(elsewhere);
    assert.equal(dialog.open, false);

    await realClick(button, () => controller.open(dialog.id, { anchor: button }));
    assert.equal(dialog.open, true);
  });

  it("respects unsaved changes confirmation when dismissing an anchored popover on outside click", () => {
    const form = { dataset: { dirty: "true" } };
    const dialog = createDialog("modal-classgroup", { modalCompact: "" }, [form]);
    const outsideEl = { closest: () => null };
    const anchorBtn = {
      getBoundingClientRect: () => ({ left: 120, right: 240, top: 160, bottom: 196 }),
    };
    const { controller, dispatch } = loadController([dialog], false, {
      modalPositionMode: "popover",
    });

    controller.open(dialog, { anchor: anchorBtn });
    assert.equal(dialog.open, true);
    assert.equal(dialog.showCalls, 1);

    dispatch("click", { target: outsideEl });
    assert.equal(dialog.open, true);
    assert.equal(form.dataset.dirty, "true");
  });

  it("uses centered showModal() for centered preference, narrow viewports, and large non-compact forms", () => {
    const compactDialog = createDialog("modal-classgroup", { modalCompact: "" });
    const bigDialog = createDialog("modal-subject", {});
    const anchorBtn = {
      getBoundingClientRect: () => ({ left: 120, right: 240, top: 160, bottom: 196 }),
    };

    // 1. User switched Small Dialogs preference to "centered"
    const centeredEnv = loadController([compactDialog, bigDialog], true, {
      modalPositionMode: "centered",
      innerWidth: 1280,
    });
    centeredEnv.controller.open(compactDialog, { anchor: anchorBtn });
    assert.equal(compactDialog.open, true);
    assert.equal(compactDialog.showModalCalls, 1);
    assert.equal(compactDialog.showCalls, 0);
    assert.equal(compactDialog.dataset.modalAnchored, undefined);

    // 2. Narrow mobile viewport (< 640px) falls back to showModal even in popover mode
    const mobileCompact = createDialog("modal-classgroup", { modalCompact: "" });
    const mobileEnv = loadController([mobileCompact], true, {
      modalPositionMode: "popover",
      innerWidth: 390,
    });
    mobileEnv.controller.open(mobileCompact, { anchor: anchorBtn });
    assert.equal(mobileCompact.open, true);
    assert.equal(mobileCompact.showModalCalls, 1);
    assert.equal(mobileCompact.showCalls, 0);

    // 3. Large non-compact form stays centered even on desktop in popover mode
    const desktopEnv = loadController([bigDialog], true, {
      modalPositionMode: "popover",
      innerWidth: 1280,
    });
    desktopEnv.controller.open(bigDialog, { anchor: anchorBtn });
    assert.equal(bigDialog.open, true);
    assert.equal(bigDialog.showModalCalls, 1);
    assert.equal(bigDialog.showCalls, 0);
  });

  it("opens shared confirmation dialog for [data-confirm-message] forms and executes submit only on accept", () => {
    const confirmDialog = createDialog("shared-confirm-dialog");
    const acceptButton = {
      id: "shared-confirm-accept",
      closest(selector) {
        return selector === "#shared-confirm-accept" ? this : null;
      },
    };
    const { dispatch } = loadController([confirmDialog], false);
    let submitted = 0;
    let prevented = false;
    const form = {
      nodeName: "FORM",
      dataset: { confirmMessage: "Delete this allocation?" },
      requestSubmit() {
        submitted += 1;
      },
    };

    dispatch("submit", {
      target: form,
      preventDefault() {
        prevented = true;
      },
    });
    assert.equal(prevented, true);
    assert.equal(confirmDialog.open, true);
    assert.equal(submitted, 0);

    dispatch("click", { target: acceptButton });
    assert.equal(confirmDialog.open, false);
    assert.equal(submitted, 1);
    assert.equal(form.dataset.confirmBypass, "1");
  });

  const pressed = (id) => ({
    id,
    dataset: {},
    closest(selector) {
      return selector === "#" + id ? this : null;
    },
  });

  it("asks about unsaved changes in the shared confirmation dialog, not a browser prompt", () => {
    for (const mode of ["popover", "centered"]) {
      const form = { dataset: { dirty: "true" } };
      const dialog = createDialog("config-dialog", { modalCompact: "" }, [form]);
      const confirmDialog = createDialog("shared-confirm-dialog");
      const env = loadController([dialog, confirmDialog], true, { modalPositionMode: mode });
      env.window.confirm = () => assert.fail("browser prompt used");
      const anchor = { getBoundingClientRect: () => ({ left: 0, right: 90, top: 0, bottom: 30 }) };
      env.controller.open(dialog, { anchor });

      env.controller.close(dialog);
      assert.equal(dialog.open, true);
      assert.equal(confirmDialog.showModalCalls, 1);

      // Backing out keeps the form and what was typed.
      env.dispatch("click", { target: confirmDialog });
      env.dispatch("close", { target: confirmDialog });
      assert.equal(confirmDialog.open, false);
      assert.equal(dialog.open, true);
      assert.equal(form.dataset.dirty, "true");

      env.controller.close(dialog);
      env.dispatch("click", { target: pressed("shared-confirm-accept") });
      assert.equal(confirmDialog.open, false);
      assert.equal(dialog.open, false);
      assert.equal(form.dataset.dirty, "false");
    }
  });

  it("leaves Escape to the confirmation dialog while it is open above a popover", () => {
    const dialog = createDialog("config-dialog", { modalCompact: "" });
    const confirmDialog = createDialog("shared-confirm-dialog");
    const { controller, dispatch } = loadController([dialog, confirmDialog]);
    controller.open(dialog, {
      anchor: { getBoundingClientRect: () => ({ left: 0, right: 90, top: 0, bottom: 30 }) },
    });
    controller.open(confirmDialog);

    dispatch("keydown", { key: "Escape", preventDefault: () => assert.fail("Escape taken") });

    assert.equal(dialog.open, true);
  });

  it("stops the browser forcing a centered dialog shut on Escape while it has unsaved changes", () => {
    const form = { dataset: { dirty: "true" } };
    const dialog = createDialog("config-dialog", {}, [form]);
    const confirmDialog = createDialog("shared-confirm-dialog");
    const { controller, dispatch } = loadController([dialog, confirmDialog]);
    controller.open(dialog);
    let prevented = 0;
    const event = { key: "Escape", preventDefault: () => { prevented += 1; } };

    dispatch("keydown", event);
    assert.equal(prevented, 1);
    assert.equal(dialog.open, true);
    assert.equal(confirmDialog.open, true);

    controller.close(confirmDialog);
    form.dataset.dirty = "false";
    dispatch("keydown", event);
    assert.equal(prevented, 1, "a clean dialog is left to the browser");
  });

  it("centers compact dialogs when no preference has been chosen", () => {
    const dialog = createDialog("modal-classgroup", { modalCompact: "" });
    const { controller } = loadController([dialog], true, { modalPositionMode: "" });
    controller.open(dialog, {
      anchor: { getBoundingClientRect: () => ({ left: 0, right: 90, top: 0, bottom: 30 }) },
    });

    assert.equal(dialog.showModalCalls, 1);
    assert.equal(dialog.showCalls, 0);
  });
});
