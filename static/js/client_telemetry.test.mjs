import assert from "node:assert/strict";
import { describe, it } from "node:test";
import telemetry from "./client_telemetry.js";

describe("client telemetry error reporting", () => {
  it("calculates consistent signatures for identical errors", () => {
    const sig1 = telemetry.getSignature("TypeError: null is not an object", "main.js", 15);
    const sig2 = telemetry.getSignature("TypeError: null is not an object", "main.js", 15);
    const sig3 = telemetry.getSignature("TypeError: null is not an object", "main.js", 16);

    assert.equal(typeof sig1, "string");
    assert.equal(sig1, sig2);
    assert.notEqual(sig1, sig3);
  });

  it("filters out benign browser notifications", () => {
    assert.equal(telemetry.isIgnoredMessage("ResizeObserver loop completed with undelivered notifications."), true);
    assert.equal(telemetry.isIgnoredMessage("Script error."), true);
    assert.equal(telemetry.isIgnoredMessage("Extension context invalidated."), true);
    assert.equal(telemetry.isIgnoredMessage("Cannot read property 'name' of undefined"), false);
  });

  it("deduplicates repeated identical errors in memory and storage", () => {
    const memoryStorage = new Map();
    const mockStorage = {
      getItem: (k) => memoryStorage.get(k) || null,
      setItem: (k, v) => memoryStorage.set(k, v),
    };

    const sig = "test-error-sig-123";
    assert.equal(telemetry.hasReported(sig, mockStorage), false);

    telemetry.markReported(sig, mockStorage);
    assert.equal(telemetry.hasReported(sig, mockStorage), true);
    assert.equal(mockStorage.getItem("shs_err_" + sig), "1");
  });

  it("transmits telemetry payload and blocks duplicates", () => {
    const sent = [];
    const mockStorage = {
      store: new Map(),
      getItem(k) { return this.store.get(k) || null; },
      setItem(k, v) { this.store.set(k, v); }
    };

    const mockSender = (url, payload) => {
      sent.push({ url, payload });
      return true;
    };

    const error1 = {
      message: "Uncaught ReferenceError: foo is not defined",
      source: "app.js",
      lineno: 10,
      stack: "Error stack here"
    };

    const firstResult = telemetry.sendTelemetry(error1, { storage: mockStorage, sender: mockSender });
    assert.equal(firstResult, true);
    assert.equal(sent.length, 1);
    assert.equal(sent[0].url, "/api/v1/telemetry/client-error/");
    assert.ok(sent[0].payload.includes("Uncaught ReferenceError: foo is not defined"));

    // Immediate second identical call should be ignored
    const secondResult = telemetry.sendTelemetry(error1, { storage: mockStorage, sender: mockSender });
    assert.equal(secondResult, false);
    assert.equal(sent.length, 1);
  });
});
