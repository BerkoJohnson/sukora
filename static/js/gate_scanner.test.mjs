import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { Script } from "node:vm";
import test from "node:test";

test("gate scanner script parses", async () => {
  const source = await readFile(
    new URL("./gate_scanner.js", import.meta.url),
    "utf8",
  );
  assert.doesNotThrow(() => new Script(source));
});
