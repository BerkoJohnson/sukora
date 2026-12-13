import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("./form_drafts.js", import.meta.url), "utf8");

class TestCustomEvent {
  constructor(type, options = {}) {
    this.type = type;
    this.detail = options.detail;
    this.bubbles = options.bubbles ?? false;
  }
}

function createListeners() {
  const listeners = new Map();
  return {
    add(type, handler) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(handler);
    },
    dispatch(type, event = {}) {
      for (const handler of listeners.get(type) ?? []) handler(event);
    },
    get(type) {
      return listeners.get(type) ?? [];
    },
  };
}

function loadScript({ storage = new Map(), failSet = false } = {}) {
  const documentListeners = createListeners();
  const formListeners = createListeners();
  const buttonListeners = createListeners();
  const windowListeners = createListeners();
  const toasts = [];
  const alpineState = { selectedStudent: null };
  const studentField = { name: "student", type: "hidden", value: "" };
  const reasonField = { name: "reason", type: "textarea", value: "" };
  const radioAMorning = {
    name: "departure_period",
    type: "radio",
    tagName: "INPUT",
    value: "morning",
    checked: false,
  };
  const radioAEvening = {
    name: "departure_period",
    type: "radio",
    tagName: "INPUT",
    value: "evening",
    checked: false,
  };
  class TestRadioNodeList extends Array {}
  const radioGroup = new TestRadioNodeList(radioAMorning, radioAEvening);
  const fields = [studentField, reasonField, radioAMorning, radioAEvening];
  fields.namedItem = (name) => {
    if (name === "departure_period") return radioGroup;
    return fields.find((field) => field.name === name) ?? null;
  };
  const saveButton = {
    addEventListener: buttonListeners.add,
  };
  const form = {
    id: "exeat-form",
    action: "/exeats/new/",
    dataset: { draftToast: "true" },
    elements: fields,
    addEventListener: formListeners.add,
    dispatchEvent(event) {
      formListeners.dispatch(event.type, event);
      return true;
    },
    getAttribute: () => null,
    querySelector: () => saveButton,
  };

  formListeners.add("draft-save", (event) => {
    event.detail.state.selectedStudent = alpineState.selectedStudent;
  });
  formListeners.add("draft-restore", (event) => {
    if (!Object.hasOwn(event.detail.state, "selectedStudent")) return;
    const student = event.detail.state.selectedStudent;
    if (student !== null && (typeof student !== "object" || typeof student.id !== "string")) {
      return;
    }
    alpineState.selectedStudent = student;
    studentField.value = student ? student.id : "";
  });

  const localStorage = {
    getItem(key) {
      return storage.has(key) ? storage.get(key) : null;
    },
    setItem(key, value) {
      if (failSet) throw new Error("Storage is unavailable");
      storage.set(key, value);
    },
    removeItem(key) {
      storage.delete(key);
    },
  };
  const document = {
    addEventListener: documentListeners.add,
    body: {
      dispatchEvent(event) {
        toasts.push(event);
        return true;
      },
    },
    querySelectorAll: () => [form],
  };
  const window = {
    addEventListener: windowListeners.add,
    confirm: () => true,
    location: { pathname: "/exeats/new/" },
  };
  class TestFormData {
    constructor(sourceForm) {
      this.form = sourceForm;
    }

    entries() {
      return this.form.elements
        .filter((field) => field.name && !field.disabled)
        .map((field) => [field.name, field.value])[Symbol.iterator]();
    }
  }

  vm.runInNewContext(SOURCE, {
    Array,
    CustomEvent: TestCustomEvent,
    Date,
    FormData: TestFormData,
    JSON,
    Object,
    RadioNodeList: TestRadioNodeList,
    console,
    document,
    localStorage,
    window,
  });
  documentListeners.dispatch("DOMContentLoaded");

  return {
    alpineState,
    buttonListeners,
    fields,
    form,
    formListeners,
    localStorage,
    reasonField,
    studentField,
    storage,
    toasts,
  };
}

function clickSave(state) {
  let defaultPrevented = false;
  state.buttonListeners.dispatch("click", {
    preventDefault() {
      defaultPrevented = true;
    },
  });
  assert.equal(defaultPrevented, true);
}

describe("form drafts", () => {
  it("restores a selected radio button", () => {
    const saved = loadScript();
    const group = saved.fields.filter((field) => field.name === "departure_period");
    group[1].checked = true;

    clickSave(saved);

    const restored = loadScript({ storage: saved.storage });
    const restoredGroup = restored.fields.filter(
      (field) => field.name === "departure_period",
    );

    assert.equal(restoredGroup[0].checked, false);
    assert.equal(restoredGroup[1].checked, true);
  });

  it("restores selected-student state, hidden ID, and other fields", () => {
    const saved = loadScript();
    const student = {
      id: "student-123",
      name: "Ama Mensah",
      admission_no: "SHS-123",
      house: "Volta",
      dorm: "Block A",
      classGroup: "2A",
      gender: "Female",
      guardian: "Kofi Mensah",
      phone: "0240000000",
    };
    saved.alpineState.selectedStudent = student;
    saved.studentField.value = student.id;
    saved.reasonField.value = "Clinic appointment";

    clickSave(saved);

    assert.equal(saved.form.dataset.savedDraft, "true");
    assert.equal(saved.toasts[0].detail.message, "Draft saved locally");

    const restored = loadScript({ storage: saved.storage });

    assert.equal(JSON.stringify(restored.alpineState.selectedStudent), JSON.stringify(student));
    assert.equal(restored.studentField.value, student.id);
    assert.equal(restored.reasonField.value, "Clinic appointment");
    assert.equal(restored.form.dataset.savedDraft, "true");
  });

  it("reports storage failure and keeps the form marked dirty", () => {
    const state = loadScript({ failSet: true });
    state.reasonField.value = "Clinic appointment";
    state.formListeners.dispatch("input");

    clickSave(state);

    assert.equal(state.form.dataset.dirty, "true");
    assert.equal(state.form.dataset.savedDraft, undefined);
    assert.equal(state.toasts[0].detail.level, "error");
    assert.match(state.toasts[0].detail.message, /could not be saved/i);
  });
});
