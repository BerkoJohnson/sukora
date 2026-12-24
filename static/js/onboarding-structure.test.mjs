import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(
  new URL("./onboarding-structure.js", import.meta.url),
  "utf8",
);

function loadScript() {
  const listeners = new Map();
  const document = {
    readyState: "loading",
    addEventListener: (type, handler) => listeners.set(type, handler),
  };
  const window = {};
  vm.runInNewContext(SOURCE, { document, window });
  return window.OnboardingStructure;
}

function plain(value) {
  return JSON.parse(JSON.stringify(value));
}

describe("onboarding structure helpers", () => {
  it("generates one unsuffixed class group or numbered divisions", () => {
    const structure = loadScript();
    const programmes = [{ name: "Agricultural Science", code: "AS" }];

    assert.deepEqual(
      plain(
        structure.generatedNames("1", "Agricultural Science", "1", programmes),
      ),
      ["1AS"],
    );
    assert.deepEqual(
      plain(
        structure.generatedNames("1", "Agricultural Science", "2", programmes),
      ),
      ["1AS1", "1AS2"],
    );
    assert.deepEqual(
      plain(
        structure.generatedNames("4", "Agricultural Science", "1", programmes),
      ),
      [],
    );
  });

  it("puts SHTS class groups apart from SHS ones", () => {
    const structure = loadScript();
    const programmes = [{ name: "Technical Studies", code: "TS" }];
    const names = (divisions) =>
      plain(
        structure.generatedNames(
          "2",
          "Technical Studies",
          divisions,
          programmes,
          "SHTS",
        ),
      );

    assert.deepEqual(names("1"), ["SHTS2TS"]);
    assert.deepEqual(names("2"), ["SHTS2TS-1", "SHTS2TS-2"]);

    const rows = [
      { school_level: "SHS", form_level: "1", programme_name: "Business" },
      { school_level: "SHTS", form_level: "1", programme_name: "Business" },
    ];
    assert.equal(structure.findDuplicateGroups("class_groups", rows).length, 0);
    rows[1].school_level = "SHS";
    assert.equal(structure.findDuplicateGroups("class_groups", rows).length, 1);
  });

  it("letters basic classes only when a year has more than one", () => {
    const structure = loadScript();

    assert.deepEqual(plain(structure.basicClassNames("P4", "1")), ["P4"]);
    assert.deepEqual(plain(structure.basicClassNames("JHS1", "3")), [
      "JHS1A",
      "JHS1B",
      "JHS1C",
    ]);
    for (const value of ["", "0", "21", "1.5"]) {
      assert.deepEqual(plain(structure.basicClassNames("P4", value)), []);
    }
  });

  it("asks about boarding only for SHS and SHTS", () => {
    const structure = loadScript();

    assert.equal(structure.hasSecondaryLevel(["KG", "JHS"]), false);
    assert.equal(structure.hasSecondaryLevel(["JHS", "SHTS"]), true);
    assert.equal(structure.hasSecondaryLevel([]), false);
  });

  it("marks a row for deletion instead of dropping its formset index", () => {
    const structure = loadScript();
    const deletion = { value: "" };
    const attributes = {};
    const row = {
      hidden: false,
      querySelector: (selector) =>
        selector === "[data-entry-delete]" ? deletion : null,
      setAttribute: (name, value) => {
        attributes[name] = value;
      },
    };

    assert.equal(structure.markDeleted(row), true);
    assert.equal(deletion.value, "on");
    assert.equal(row.hidden, true);
    assert.equal(attributes["aria-hidden"], "true");
    assert.equal(structure.markDeleted(null), false);
  });

  it("exposes dependent sections only when their parent records exist", () => {
    const structure = loadScript();

    assert.deepEqual(
      plain(structure.structureAvailability([], [], [])),
      { houses: false, dormitories: false, programmes: false },
    );
    assert.deepEqual(
      plain(
        structure.structureAvailability(
          ["North"],
          [{ name: "Block" }],
          [{ code: "AS" }],
        ),
      ),
      { houses: true, dormitories: true, programmes: true },
    );
  });

  it("protects parent rows while linked child records remain", () => {
    const structure = loadScript();
    assert.equal(
      structure.hasLinkedValues(
        "houses",
        { name: "North House" },
        { dormitories: [{ house: "north house" }], rooms: [] },
      ),
      true,
    );
    assert.equal(
      structure.hasLinkedValues(
        "dormitories",
        { house: "North House", name: "Block", gender: "M" },
        { rooms: [{ house: "north house", name: "block", gender: "M" }] },
      ),
      true,
    );
    assert.equal(
      structure.hasLinkedValues(
        "programmes",
        { name: "Agricultural Science" },
        { classGroups: [{ programme: "agricultural science" }] },
      ),
      true,
    );
  });

  it("tracks case-insensitive duplicates using each structure's natural key", () => {
    const structure = loadScript();
    const duplicateIndices = (section, entries) =>
      plain(structure.findDuplicateGroups(section, entries)).map(
        ({ field, indices }) => ({ field, indices }),
      );

    assert.deepEqual(
      duplicateIndices("houses", [
        { name: "North House" },
        { name: " north house " },
        { name: "South House" },
      ]),
      [{ field: "name", indices: [0, 1] }],
    );
    assert.deepEqual(
      duplicateIndices("dormitories", [
        { house_name: "North", gender: "M", name: "Block" },
        { house_name: "north", gender: "m", name: " block " },
        { house_name: "South", gender: "M", name: "Block" },
      ]),
      [{ field: "name", indices: [0, 1] }],
    );
    assert.deepEqual(
      duplicateIndices("rooms", [
        {
          house_name: "North",
          dormitory_gender: "M",
          dormitory_name: "Block",
          name: "Room 1",
        },
        {
          house_name: "north",
          dormitory_gender: "m",
          dormitory_name: "block",
          name: " room 1 ",
        },
        {
          house_name: "North",
          dormitory_gender: "M",
          dormitory_name: "Other Block",
          name: "Room 1",
        },
      ]),
      [{ field: "name", indices: [0, 1] }],
    );
    assert.deepEqual(
      duplicateIndices("programmes", [
        { name: "General Arts", code: "GA" },
        { name: " general arts ", code: "ARTS" },
      ]),
      [{ field: "name", indices: [0, 1] }],
    );
    assert.deepEqual(
      duplicateIndices("programmes", [
        { name: "General Arts", code: "GA" },
        { name: "Business", code: " ga " },
      ]),
      [{ field: "code", indices: [0, 1] }],
    );
    assert.deepEqual(
      duplicateIndices("class_groups", [
        { form_level: "1", programme_name: "General Arts" },
        { form_level: "1", programme_name: " general arts " },
        { form_level: "2", programme_name: "General Arts" },
      ]),
      [{ field: "programme_name", indices: [0, 1] }],
    );
  });
});
