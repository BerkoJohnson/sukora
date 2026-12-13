import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(
  new URL("./table_pagination.js", import.meta.url),
  "utf8",
);

function loadComponent() {
  const documentListeners = new Map();
  const components = new Map();
  const document = {
    addEventListener: (type, listener) =>
      documentListeners.set(type, listener),
  };
  const Alpine = {
    data: (name, factory) => components.set(name, factory),
  };

  vm.runInNewContext(SOURCE, { document, Alpine });
  documentListeners.get("alpine:init")();

  return components.get("tablePagination");
}

test("paginates rows in ten-item ranges and clamps page navigation", () => {
  const pagination = loadComponent()(21);

  assert.equal(pagination.pageCount, 3);
  assert.equal(pagination.startIndex, 1);
  assert.equal(pagination.endIndex, 10);
  assert.equal(pagination.rowIsVisible(9), true);
  assert.equal(pagination.rowIsVisible(10), false);

  pagination.nextPage();
  assert.equal(pagination.startIndex, 11);
  assert.equal(pagination.endIndex, 20);
  assert.equal(pagination.rowIsVisible(10), true);
  assert.equal(pagination.rowIsVisible(20), false);

  pagination.nextPage();
  pagination.nextPage();
  assert.equal(pagination.currentPage, 3);
  assert.equal(pagination.startIndex, 21);
  assert.equal(pagination.endIndex, 21);

  pagination.previousPage();
  pagination.previousPage();
  pagination.previousPage();
  assert.equal(pagination.currentPage, 1);
});

test("reports an empty range for tables without rows", () => {
  const pagination = loadComponent()(0);

  assert.equal(pagination.pageCount, 1);
  assert.equal(pagination.startIndex, 0);
  assert.equal(pagination.endIndex, 0);
});

test("moves to and reports an invalid control on a hidden page", () => {
  const pagination = loadComponent()(21);
  let invalidHandler;
  let prevented = false;
  let validityReported = false;

  pagination.$el = {
    addEventListener: (type, handler, capture) => {
      assert.equal(type, "invalid");
      assert.equal(capture, true);
      invalidHandler = handler;
    },
  };
  pagination.$nextTick = (callback) => callback();
  pagination.init();

  invalidHandler({
    target: {
      closest: () => ({ dataset: { tablePaginationIndex: "15" } }),
      reportValidity: () => {
        validityReported = true;
      },
    },
    preventDefault: () => {
      prevented = true;
    },
  });

  assert.equal(pagination.currentPage, 2);
  assert.equal(prevented, true);
  assert.equal(validityReported, true);
});
