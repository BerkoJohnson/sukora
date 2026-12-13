// Behavior tests for the offline roll-call queue.
//
// The queue listener must react to the events the bundled htmx actually emits
// and read the payload shape that bundle produces. Run with:
//   node --test static/js

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("./roll_call_offline.js", import.meta.url), "utf8");

const ENTRY_ID = "b6ff8d85-e538-471f-8afb-ca6381b0691d";
const ENTRY_URL = `/operations/roll-call/entry/${ENTRY_ID}/`;

function makeClassList() {
  const removed = [];
  const added = [];
  return { removed, added, remove: (...c) => removed.push(...c), add: (...c) => added.push(...c) };
}

function loadScript({ includeRandomUUID = true, failStorageWrites = false } = {}) {
  const listeners = new Map();
  const storage = new Map();
  const toastEvents = [];
  const fetchCalls = [];
  const target = { id: `entry-row-${ENTRY_ID}`, classList: makeClassList() };
  let fetchHandler = () => {
    throw new Error("flushQueue should not reach the network while offline");
  };

  const sandbox = {
    document: {
      body: {
        dispatchEvent: (event) => toastEvents.push(event),
      },
      addEventListener: (type, handler) => {
        if (!listeners.has(type)) listeners.set(type, []);
        listeners.get(type).push(handler);
      },
      getElementById: (id) => (id === `entry-row-${ENTRY_ID}` ? target : null),
      querySelector: () => null,
      cookie: "csrftoken=test-token",
      createElement: () => ({ classList: makeClassList(), dataset: {} }),
    },
    localStorage: {
      getItem: (key) => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => {
        if (failStorageWrites) throw new Error("storage unavailable");
        storage.set(key, String(value));
      },
    },
    navigator: { onLine: false },
    FormData,
    fetch: (...args) => {
      fetchCalls.push(args);
      return fetchHandler(...args);
    },
    setInterval: () => 0,
    setTimeout: () => 0,
    console,
    CustomEvent: class {
      constructor(type, options = {}) {
        this.type = type;
        this.detail = options.detail;
      }
    },
  };
  if (includeRandomUUID) {
    sandbox.crypto = { randomUUID: () => "11111111-2222-3333-4444-555555555555" };
  }
  sandbox.window = {
    addEventListener: sandbox.document.addEventListener,
  };
  sandbox.globalThis = sandbox;

  vm.createContext(sandbox);
  vm.runInContext(SOURCE, sandbox);

  const dispatch = (type, detail) => {
    for (const handler of listeners.get(type) ?? []) {
      handler({ detail });
    }
  };
  const queue = () => JSON.parse(storage.get("eden_roll_call_offline_queue") ?? "[]");

  return {
    dispatch,
    dispatchOnline: async () => {
      await Promise.all((listeners.get("online") ?? []).map((handler) => handler()));
    },
    queue,
    storage,
    target,
    listeners,
    toastEvents,
    fetchCalls,
    isOnline: () => vm.runInContext("navigator.onLine", sandbox),
    setOnline: (online) => {
      sandbox.navigator.onLine = online;
    },
    setFetchHandler: (handler) => {
      fetchHandler = handler;
    },
  };
}

function networkErrorDetail(action = ENTRY_URL, status = "Present", entryId = ENTRY_ID, remarks = "") {
  return {
    ctx: {
      sourceElement: { id: "entry-form" },
      request: {
        action,
        method: "POST",
        headers: {},
        body: new URLSearchParams(
          status || remarks ? { status, remarks } : {},
        ),
      },
      target: { id: `entry-row-${entryId}`, classList: makeClassList() },
      status: "error: TypeError: Failed to fetch",
    },
    error: new TypeError("Failed to fetch"),
  };
}

describe("roll call offline queue", () => {
  let env;

  beforeEach(() => {
    env = loadScript();
  });

  it("saves an attendance mark when the bundled htmx reports a network error", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail());

    const saved = queue();
    assert.equal(saved.length, 1);
    assert.equal(saved[0].entryId, ENTRY_ID);
    assert.equal(saved[0].status, "Present");
    assert.equal(saved[0].url, ENTRY_URL);
    assert.ok(saved[0].idempotencyKey, "replays need a stable idempotency key");
  });

  it("marks the row with the optimistic colour for the saved status", () => {
    const detail = networkErrorDetail(ENTRY_URL, "Absent");

    env.dispatch("htmx:error", detail);

    assert.ok(detail.ctx.target.classList.added.includes("bg-rose-50/30"));
  });

  it("keeps only the newest mark for an attendance row", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Present"));
    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent"));

    const saved = queue();
    assert.equal(saved.length, 1);
    assert.equal(saved[0].status, "Absent");
  });

  it("creates a new operation key when the offline mark status changes", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Present"));
    const firstKey = queue()[0].idempotencyKey;
    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent"));

    assert.notEqual(queue()[0].idempotencyKey, firstKey);
  });

  it("preserves the operation key for an identical retry", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent", ENTRY_ID, "Original"));
    const firstKey = queue()[0].idempotencyKey;
    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent", ENTRY_ID, "Original"));

    assert.equal(queue()[0].idempotencyKey, firstKey);
  });

  it("creates a new operation key when offline remarks change", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent", ENTRY_ID, "Original"));
    const firstKey = queue()[0].idempotencyKey;
    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent", ENTRY_ID, "Edited"));

    assert.notEqual(queue()[0].idempotencyKey, firstKey);
  });

  it("replaces a queued mark in place without changing its queue priority", () => {
    const secondId = "second-entry";
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Present", ENTRY_ID));
    dispatch(
      "htmx:error",
      networkErrorDetail(`/operations/roll-call/entry/${secondId}/`, "Present", secondId),
    );
    dispatch("htmx:error", networkErrorDetail(ENTRY_URL, "Absent", ENTRY_ID));

    assert.deepEqual(queue().map((item) => item.entryId), [ENTRY_ID, secondId]);
    assert.equal(queue()[0].status, "Absent");
  });

  it("creates an idempotency key when crypto.randomUUID is unavailable", () => {
    env = loadScript({ includeRandomUUID: false });

    env.dispatch("htmx:error", networkErrorDetail());

    assert.equal(env.queue().length, 1);
    assert.match(env.queue()[0].idempotencyKey, /^offline-/);
  });

  it("retains a mark rejected with a conflict and surfaces the failure", async () => {
    const { dispatch, queue, setOnline, setFetchHandler, fetchCalls } = env;
    dispatch("htmx:error", networkErrorDetail());
    setFetchHandler(async () => ({ ok: false, status: 409 }));
    setOnline(true);
    assert.equal(env.isOnline(), true);
    env.dispatch("DOMContentLoaded");
    await new Promise((resolve) => setImmediate(resolve));

    assert.equal(fetchCalls.length, 1);
    assert.equal(queue().length, 1);
    assert.ok(env.toastEvents.some((event) => event.detail.message.includes("could not be synced")));
  });

  it("clears a mark only after a successful replay", async () => {
    const { dispatch, queue, setOnline, setFetchHandler, fetchCalls } = env;
    dispatch("htmx:error", networkErrorDetail());
    setFetchHandler(async () => ({ ok: true, status: 200 }));
    setOnline(true);

    env.dispatch("DOMContentLoaded");
    await new Promise((resolve) => setImmediate(resolve));

    assert.equal(fetchCalls.length, 1);
    assert.deepEqual(queue(), []);
  });

  it("announces local queue storage failures to the user", () => {
    env = loadScript({ failStorageWrites: true });

    const detail = networkErrorDetail();
    env.dispatch("htmx:error", detail);

    assert.ok(
      env.toastEvents.some(
        (event) =>
          event.type === "showToast" &&
          event.detail.level === "error" &&
          event.detail.message.includes("could not be saved"),
      ),
    );
    assert.equal(detail.ctx.target.classList.added.length, 0);
  });

  it("drops a server-rejected mark after three attempts and alerts the officer", async () => {
    env.dispatch("htmx:error", networkErrorDetail());
    env.setOnline(true);
    env.setFetchHandler(async () => ({ ok: false, status: 500 }));

    for (let attempt = 0; attempt < 3; attempt += 1) {
      await env.dispatchOnline();
    }

    assert.equal(env.queue().length, 0);
    assert.ok(env.toastEvents.some((event) => event.detail.message.includes("repeated attempts")));
  });

  it("does not replay marks older than the roll-call session window", async () => {
    env.dispatch("htmx:error", networkErrorDetail());
    const queued = env.queue();
    queued[0].timestamp = Date.now() - 60 * 60 * 1000 - 1;
    env.storage.set("eden_roll_call_offline_queue", JSON.stringify(queued));
    env.setOnline(true);

    await env.dispatchOnline();

    assert.equal(env.fetchCalls.length, 0);
    assert.equal(env.queue().length, 0);
    assert.ok(env.toastEvents.some((event) => event.detail.message.includes("stale")));
  });

  it("ignores network errors from requests that are not attendance marks", () => {
    const { dispatch, queue } = env;

    dispatch("htmx:error", networkErrorDetail("/operations/gate/log/", "Present"));

    assert.deepEqual(queue(), []);
  });

  it("does not queue a mark when the server answered with an error status", () => {
    const { dispatch, queue } = env;

    // A 4xx/5xx response means the server has the record, so replaying it
    // later would double-apply the mark.
    dispatch("htmx:response:error", {
      ctx: {
        request: { action: ENTRY_URL, method: "POST", headers: {}, body: new URLSearchParams({ status: "Present" }) },
        response: { status: 500, headers: {}, raw: {} },
        target: { id: `entry-row-${ENTRY_ID}`, classList: makeClassList() },
      },
    });

    assert.deepEqual(queue(), []);
  });
});
