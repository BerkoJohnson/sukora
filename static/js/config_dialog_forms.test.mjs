// Settings pop-ups keep what was typed when the server refuses a save.
//   node --test static/js

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const read = (path) =>
  readFileSync(new URL(path, import.meta.url), "utf8").replaceAll("\r\n", "\n");
const SOURCE = read("./config_dialog_forms.js");
const HUB = read("../../templates/core/config/hub.html");
const TOASTS = read("../../templates/components/toasts.html");

class FakeElement {
  constructor(tag) {
    Object.assign(this, { tag, dataset: {}, attributes: {}, children: [], textContent: "" });
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  removeAttribute(name) { delete this.attributes[name]; }
  append(...items) { items.forEach((item) => { item.parent = this; this.children.push(item); }); }
  prepend(item) { item.parent = this; this.children.unshift(item); }
  remove() { this.parent.children = this.parent.children.filter((item) => item !== this); }
  focus() { this.focused = true; }
  scrollIntoView() {}
}

function makeForm({ optedIn = true } = {}) {
  const form = new FakeElement("form");
  form.action = "/configuration/save/house/";
  form.typed = { name: "Typed name" };
  form.buttons = [{ disabled: false }, { disabled: true }];
  form.matches = () => optedIn;
  form.querySelectorAll = () => form.buttons;
  form.querySelector = () =>
    form.children.find((child) => "dialogFormErrors" in child.dataset) || null;
  return form;
}

function answer(body, { status = 200, json = true, redirected = false, url = "" } = {}) {
  return {
    ok: status < 400, status, redirected, url,
    headers: { get: () => (json ? "application/json" : "text/html") },
    json: async () => body,
  };
}

function load(reply) {
  const listeners = {};
  const windowListeners = {};
  const page = { toasts: [], visited: [], requests: [] };
  vm.runInNewContext(SOURCE, {
    document: {
      addEventListener: (type, handler) => { listeners[type] = handler; },
      createElement: (tag) => new FakeElement(tag),
      body: { dispatchEvent: (event) => page.toasts.push(event.detail) },
    },
    window: {
      addEventListener: (type, handler) => { windowListeners[type] = handler; },
      location: { assign: (url) => page.visited.push(url) },
    },
    FormData: class {
      constructor(form) { this.values = Object.entries(form.typed); }
      append(...pair) { this.values.push(pair); }
    },
    CustomEvent: class { constructor(type, init) { Object.assign(this, { type }, init); } },
    fetch: (url, options) => {
      page.requests.push({ url, options });
      return reply();
    },
  });
  page.submit = (form, { defaultPrevented = false } = {}) => {
    const event = {
      target: form, submitter: null, defaultPrevented,
      preventDefault() { this.defaultPrevented = true; },
    };
    listeners.submit(event);
    return event;
  };
  page.close = (form) => listeners.close({ target: { querySelectorAll: () => [form] } });
  page.restore = () => windowListeners.pageshow();
  return page;
}

const settle = () => new Promise((resolve) => setImmediate(resolve));
const errorsIn = (form) =>
  form.querySelector()?.children[1].children.map((item) => item.textContent);

describe("settings pop-up forms", () => {
  it("lists the reasons and stays open with everything typed", async () => {
    const form = makeForm();
    const page = load(async () => answer({ errors: ["Name: Required.", "Code: Taken."] }, { status: 422 }));
    assert.equal(page.submit(form).defaultPrevented, true);
    assert.equal(form.buttons[0].disabled, true);
    await settle();

    assert.deepEqual(errorsIn(form), ["Name: Required.", "Code: Taken."]);
    assert.equal(form.querySelector().focused, true);
    assert.deepEqual(form.typed, { name: "Typed name" });
    assert.equal(form.dataset.dirty, "true");
    assert.deepEqual(page.visited, []);
    assert.deepEqual(form.buttons.map((button) => button.disabled), [false, true]);
    assert.equal(page.requests[0].options.headers["X-Dialog-Form"], "1");
  });

  it("replaces the old reasons on the next try and clears them on close", async () => {
    const form = makeForm();
    const replies = [["First."], ["Second."]];
    const page = load(async () => answer({ errors: replies.shift() }, { status: 422 }));
    page.submit(form);
    await settle();
    page.submit(form);
    await settle();
    assert.equal(form.children.length, 1);
    assert.deepEqual(errorsIn(form), ["Second."]);
    page.close(form);
    assert.equal(form.children.length, 0);
  });

  it("opens the next page after a good save, and saves only once", async () => {
    const form = makeForm();
    const page = load(async () => answer({ redirect: "/configuration/?configuration_tab=people" }));
    page.submit(form);
    page.submit(form);
    await settle();
    assert.equal(page.requests.length, 1);
    assert.deepEqual(page.visited, ["/configuration/?configuration_tab=people"]);
    page.restore();
    assert.equal(form.buttons[0].disabled, false);
  });

  it("explains a lost connection, a refusal and a server fault", async () => {
    for (const [reply, words] of [
      [async () => { throw new TypeError("offline"); }, /Check your connection/],
      [async () => answer(null, { status: 403, json: false }), /do not have permission/],
      [async () => answer(null, { status: 500, json: false }), /Please try again/],
    ]) {
      const form = makeForm();
      load(reply).submit(form);
      await settle();
      assert.match(errorsIn(form)[0], words);
    }
  });

  it("follows a redirect that did not come from the form", async () => {
    const page = load(async () => answer(null, { json: false, redirected: true, url: "/login/" }));
    page.submit(makeForm());
    await settle();
    assert.deepEqual(page.visited, ["/login/"]);
  });

  it("uses a message when the pop-up was closed while saving", async () => {
    const form = makeForm();
    const page = load(async () => answer({ errors: ["Name: Required."] }, { status: 422 }));
    page.submit(form);
    page.close(form);
    await settle();
    assert.equal(form.children.length, 0);
    assert.deepEqual(page.toasts.map((toast) => toast.message), ["Name: Required."]);
  });

  it("leaves other forms, and forms still asking to confirm, alone", () => {
    const page = load(async () => answer({}));
    assert.equal(page.submit(makeForm({ optedIn: false })).defaultPrevented, false);
    page.submit(makeForm(), { defaultPrevented: true });
    assert.equal(page.requests.length, 0);
  });
});

describe("'Also a teacher' box", () => {
  function staffForm() {
    const start = HUB.indexOf("let alsoTeaches = false;");
    const end = HUB.indexOf("if (houseSelect) {\n", HUB.indexOf('isTeacherCheckbox.addEventListener("change"'));
    assert.ok(start > 0 && end > start);
    const box = { checked: false, disabled: false, addEventListener(_, run) { this.change = run; } };
    const role = { value: "", addEventListener(_, run) { this.change = run; } };
    const nothing = ["isTeacherContainer", "isTeacherHelp", "academicDutiesSection", "departmentSelect",
      "departmentContainer", "headedDeptsContainer", "formMasterContainer", "houseDormSection",
      "houseSelect", "dormList", "dormEmptyMsg"];
    const context = vm.createContext({
      roleSelect: role, isTeacherCheckbox: box,
      headedDeptCheckboxes: [], formMasterCheckboxes: [],
      toggleBlockVisible() {}, getCheckedDormIds: () => new Set(), renderDormitoriesForHouse() {},
      NON_TEACHING_ROLES: new Set(["BURSAR"]),
      BOARDING_HOUSE_ROLES: new Set(["HOUSEMASTER"]),
      ...Object.fromEntries(nothing.map((name) => [name, null])),
    });
    vm.runInContext(HUB.slice(start, end), context);
    return {
      box,
      open: (value, teaches) => {
        role.value = value;
        vm.runInContext(`alsoTeaches = ${teaches}; updateStaffRoleAndHouseUI();`, context);
      },
      choose: (value) => { role.value = value; role.change(); },
      tick: (value) => { box.checked = value; box.change(); },
    };
  }

  it("is only ticked for a new person while Teacher is chosen", () => {
    const form = staffForm();
    form.open("TEACHER", false);
    assert.deepEqual([form.box.checked, form.box.disabled], [true, true]);
    form.choose("HOUSEMASTER");
    assert.deepEqual([form.box.checked, form.box.disabled], [false, false]);
  });

  it("remembers a tick through other roles", () => {
    const form = staffForm();
    form.open("HOUSEMASTER", false);
    form.tick(true);
    form.choose("BURSAR");
    assert.equal(form.box.checked, false);
    form.choose("HOUSEMASTER");
    assert.equal(form.box.checked, true);
  });

  it("keeps the setting of someone who already teaches", () => {
    const form = staffForm();
    form.open("HOUSEMASTER", true);
    assert.equal(form.box.checked, true);
  });
});

describe("messages when the server refuses a request", () => {
  function toastsFor(trigger) {
    const start = TOASTS.indexOf('document.body.addEventListener("htmx:response:error"');
    const end = TOASTS.indexOf('document.body.addEventListener("htmx:error"');
    const toasts = [];
    let handler;
    vm.runInNewContext(TOASTS.slice(start, end), {
      document: { body: {
        addEventListener: (_, run) => { handler = run; },
        dispatchEvent: (event) => toasts.push(event.detail.message),
      } },
      CustomEvent: class { constructor(type, init) { Object.assign(this, init); } },
    });
    handler({ detail: { ctx: { hx: trigger ? { trigger } : {} } } });
    return toasts;
  }

  it("adds nothing when the server gave its own reason", () => {
    assert.deepEqual(toastsFor('{"showToast": {"level": "error", "message": "On exeat."}}'), []);
  });

  it("still warns when no reason came back", () => {
    assert.equal(toastsFor(null).length, 1);
    assert.equal(toastsFor('{"rosterChanged": true}').length, 1);
  });
});
