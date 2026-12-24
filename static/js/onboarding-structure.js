(function (global) {
  "use strict";

  function generatedNames(
    formLevel,
    programmeName,
    divisions,
    programmes,
    schoolLevel = "SHS",
  ) {
    const programme = programmes.find((item) => item.name === programmeName);
    const count = Number.parseInt(divisions, 10);
    if (!["1", "2", "3"].includes(String(formLevel)) || !programme?.code) {
      return [];
    }
    if (!Number.isInteger(count) || count < 1 || count > 20) {
      return [];
    }
    const isTechnical = schoolLevel === "SHTS";
    const base = `${isTechnical ? "SHTS" : ""}${formLevel}${programme.code.toUpperCase()}`;
    const separator = isTechnical ? "-" : "";
    return count === 1
      ? [base]
      : Array.from(
          { length: count },
          (_, index) => `${base}${separator}${index + 1}`,
        );
  }

  function basicClassNames(year, value) {
    const count = Number(value);
    if (!Number.isInteger(count) || count < 1 || count > 20) {
      return [];
    }
    return count === 1
      ? [year]
      : Array.from(
          { length: count },
          (_, index) => `${year}${String.fromCharCode(65 + index)}`,
        );
  }

  function initializeClassCounts(root) {
    root?.querySelectorAll("[data-class-year]").forEach((input) => {
      const output = input.parentElement.querySelector("[data-class-names]");
      const show = () => {
        const names = basicClassNames(input.dataset.classYear, input.value);
        output.textContent =
          names.length > 3
            ? `${names[0]} to ${names[names.length - 1]}`
            : names.join(", ");
      };
      input.addEventListener("input", show);
      show();
    });
  }

  function hasSecondaryLevel(levels) {
    return levels.some((level) => level === "SHS" || level === "SHTS");
  }

  // Day or boarding is asked only when SHS or SHTS is ticked.
  function initializeLevels(root) {
    const section = root?.querySelector("[data-secondary-only]");
    if (!section) {
      return;
    }
    const boxes = Array.from(root.querySelectorAll('input[name="enabled_levels"]'));
    const show = () => {
      section.hidden = !hasSecondaryLevel(
        boxes.filter((box) => box.checked).map((box) => box.value),
      );
    };
    root.addEventListener("change", show);
    show();
  }

  function uniqueBy(values, key) {
    const result = new Map();
    values.forEach((value) => {
      const label = String(key(value) || "").trim();
      if (label && !result.has(label.toLocaleLowerCase())) {
        result.set(label.toLocaleLowerCase(), value);
      }
    });
    return Array.from(result.values());
  }

  function markDeleted(row) {
    const deletion = row?.querySelector("[data-entry-delete]");
    if (!row || !deletion) {
      return false;
    }
    deletion.value = "on";
    row.hidden = true;
    row.setAttribute("aria-hidden", "true");
    return true;
  }

  function structureAvailability(houseValues, dormitoryValues, programmeValues) {
    return {
      houses: houseValues.length > 0,
      dormitories: dormitoryValues.length > 0,
      programmes: programmeValues.length > 0,
    };
  }

  function hasLinkedValues(sectionKey, record, dependents) {
    const equal = (left, right) =>
      String(left || "").trim().toLocaleLowerCase() ===
      String(right || "").trim().toLocaleLowerCase();
    if (sectionKey === "houses") {
      return [...dependents.dormitories, ...dependents.rooms].some((item) =>
        equal(item.house, record.name),
      );
    }
    if (sectionKey === "dormitories") {
      return dependents.rooms.some(
        (item) =>
          equal(item.house, record.house) &&
          equal(item.name, record.name) &&
          item.gender === record.gender,
      );
    }
    if (sectionKey === "programmes") {
      return dependents.classGroups.some((item) =>
        equal(item.programme, record.name),
      );
    }
    return false;
  }

  const duplicateRules = {
    houses: [{ fields: ["name"], field: "name", label: "House name" }],
    dormitories: [
      {
        fields: ["house_name", "gender", "name"],
        field: "name",
        label: "Dormitory",
      },
    ],
    rooms: [
      {
        fields: [
          "house_name",
          "dormitory_gender",
          "dormitory_name",
          "name",
        ],
        field: "name",
        label: "Room",
      },
    ],
    programmes: [
      { fields: ["name"], field: "name", label: "Programme name" },
      { fields: ["code"], field: "code", label: "Programme code" },
    ],
    class_groups: [
      {
        fields: ["school_level", "form_level", "programme_name"],
        field: "programme_name",
        label: "Class-group form and programme",
      },
    ],
  };

  function findDuplicateGroups(sectionKey, entries) {
    const groups = new Map();
    (duplicateRules[sectionKey] || []).forEach((rule) => {
      entries.forEach((entry, index) => {
        const values = rule.fields.map((field) =>
          String(entry[field] || (field === "school_level" ? "SHS" : ""))
            .trim()
            .toLocaleLowerCase(),
        );
        if (values.some((value) => !value)) {
          return;
        }
        const key = JSON.stringify([rule.field, values]);
        if (!groups.has(key)) {
          groups.set(key, {
            field: rule.field,
            label: rule.label,
            indices: [],
          });
        }
        groups.get(key).indices.push(index);
      });
    });
    return Array.from(groups.values()).filter((group) => group.indices.length > 1);
  }

  function initialize(root) {
    if (!root || root.dataset.structureInitialized === "true") {
      return;
    }
    root.dataset.structureInitialized = "true";
    const source = document.getElementById("onboarding-structure-options");
    const saved = source ? JSON.parse(source.textContent) : {};
    const baseHouses = saved.houses || [];
    const baseDormitories = saved.dormitories || [];
    const baseProgrammes = saved.programmes || [];
    const onlyClassLevel = root.dataset.classLevel || "SHS";
    const sections = new Map(
      Array.from(root.querySelectorAll("[data-structure-section]")).map(
        (section) => [section.dataset.structureSection, section],
      ),
    );

    function liveRows(key) {
      const section = sections.get(key);
      if (!section) {
        return [];
      }
      return Array.from(section.querySelectorAll("[data-entry-row]")).filter(
        (row) => !row.hidden && row.querySelector("[data-entry-delete]")?.value !== "on",
      );
    }

    function fieldValue(row, suffix) {
      const field = row.querySelector(`[name$="-${suffix}"]`);
      return field ? field.value.trim() : "";
    }

    function classLevel(row) {
      return fieldValue(row, "school_level") || onlyClassLevel;
    }

    function houses() {
      const fromRows = liveRows("houses")
        .map((row) => fieldValue(row, "name"))
        .filter(Boolean);
      return uniqueBy([...baseHouses, ...fromRows], (value) => value).sort(
        (left, right) => left.localeCompare(right),
      );
    }

    function dormitories() {
      const fromRows = liveRows("dormitories")
        .map((row) => ({
          house: fieldValue(row, "house_name"),
          name: fieldValue(row, "name"),
          gender: fieldValue(row, "gender"),
        }))
        .filter((item) => item.house && item.name && item.gender);
      return uniqueBy(
        [...baseDormitories, ...fromRows],
        (item) => `${item.house}\u0000${item.gender}\u0000${item.name}`,
      );
    }

    function programmes() {
      const fromRows = liveRows("programmes")
        .map((row) => ({
          name: fieldValue(row, "name"),
          code: fieldValue(row, "code").toUpperCase(),
        }))
        .filter((item) => item.name && item.code);
      return uniqueBy([...fromRows, ...baseProgrammes], (item) => item.name);
    }

    function linkedRows(key) {
      if (key === "houses") {
        return {
          dormitories: liveRows("dormitories").map((row) => ({
            house: fieldValue(row, "house_name"),
          })),
          rooms: liveRows("rooms").map((row) => ({
            house: fieldValue(row, "house_name"),
          })),
        };
      }
      if (key === "dormitories") {
        return {
          rooms: liveRows("rooms").map((row) => ({
            house: fieldValue(row, "house_name"),
            name: fieldValue(row, "dormitory_name"),
            gender: fieldValue(row, "dormitory_gender"),
          })),
        };
      }
      if (key === "programmes") {
        return {
          classGroups: liveRows("class_groups").map((row) => ({
            programme: fieldValue(row, "programme_name"),
          })),
        };
      }
      return {};
    }

    function refreshDuplicateTracking() {
      root
        .querySelectorAll('[data-duplicate-invalid="true"]')
        .forEach((field) => {
          field.removeAttribute("aria-invalid");
          field.classList.remove("border-rose-500");
          delete field.dataset.duplicateInvalid;
        });

      const messages = [];
      Object.keys(duplicateRules).forEach((key) => {
        const rows = liveRows(key);
        const entries = rows.map((row) => {
          const entry = {};
          duplicateRules[key].forEach((rule) => {
            rule.fields.forEach((field) => {
              entry[field] =
                field === "school_level" ? classLevel(row) : fieldValue(row, field);
            });
          });
          return entry;
        });
        findDuplicateGroups(key, entries).forEach((group) => {
          group.indices.forEach((index) => {
            const field = rows[index].querySelector(
              `[name$="-${group.field}"]`,
            );
            if (field) {
              field.dataset.duplicateInvalid = "true";
              field.setAttribute("aria-invalid", "true");
              field.classList.add("border-rose-500");
            }
          });
          messages.push(
            `${group.label} is duplicated in rows ${group.indices
              .map((index) => index + 1)
              .join(" and ")}.`,
          );
        });
      });

      const feedback = root.querySelector("[data-duplicate-feedback]");
      if (feedback) {
        feedback.textContent = messages.join(" ");
        feedback.hidden = messages.length === 0;
      }
    }

    function updateSelect(select, values, placeholder) {
      const selected = select.value;
      const options = [new Option(placeholder, "")];
      values.forEach((value) => {
        const label = typeof value === "string" ? value : value.name;
        const option = new Option(label, label);
        if (typeof value !== "string") {
          option.dataset.house = value.house || "";
          option.dataset.gender = value.gender || "";
        }
        options.push(option);
      });
      select.replaceChildren(...options);
      if (values.some((value) => (typeof value === "string" ? value : value.name) === selected)) {
        select.value = selected;
      }
      select.disabled = values.length === 0;
    }

    function refresh() {
      const houseValues = houses();
      const dormitoryValues = dormitories();
      const programmeValues = programmes();
      const houseOptions = houseValues;
      const programmeOptions = programmeValues;

      ["dormitories", "rooms"].forEach((key) => {
        const section = sections.get(key);
        if (!section) {
          return;
        }
        section.querySelectorAll('select[name$="-house_name"]').forEach((select) => {
          updateSelect(select, houseOptions, "Choose a house");
        });
      });
      const roomSection = sections.get("rooms");
      if (roomSection) {
        roomSection.querySelectorAll("[data-entry-row]").forEach((row) => {
          const house = fieldValue(row, "house_name");
          const gender = fieldValue(row, "dormitory_gender");
          const select = row.querySelector('select[name$="-dormitory_name"]');
          if (select) {
            const options = uniqueBy(
              dormitoryValues.filter(
              (item) =>
                item.house.toLocaleLowerCase() === house.toLocaleLowerCase() &&
                item.gender === gender,
              ),
              (item) => item.name,
            );
            updateSelect(select, options, "Choose a dormitory");
          }
        });
      }
      const classSection = sections.get("class_groups");
      if (classSection) {
        classSection
          .querySelectorAll('select[name$="-programme_name"]')
          .forEach((select) => {
            updateSelect(select, programmeOptions, "Choose a programme");
          });
        classSection.querySelectorAll("[data-entry-row]").forEach((row) => {
          const programmeName = fieldValue(row, "programme_name");
          const divisions = row.querySelector('input[name$="-divisions"]');
          if (programmeName && divisions && !divisions.value) {
            divisions.value = "1";
          }
          const names = generatedNames(
            fieldValue(row, "form_level"),
            fieldValue(row, "programme_name"),
            fieldValue(row, "divisions"),
            programmeValues,
            classLevel(row),
          );
          const output = row.querySelector("[data-generated-class-groups]");
          if (output) {
            output.textContent = names.length ? names.join(", ") : "Choose a coded programme";
          }
        });
      }

      const available = structureAvailability(
        houseValues,
        dormitoryValues,
        programmeValues,
      );
      sections.forEach((section) => {
        const parent = section.dataset.dependsOn;
        if (parent) {
          section.hidden = !available[parent];
          section.dataset.hasParent = String(available[parent]);
          const toggle = section.querySelector('input[type="checkbox"]');
          if (toggle) {
            toggle.disabled = !available[parent];
            if (!available[parent]) {
              toggle.checked = false;
            }
          }
        }
      });
      refreshDuplicateTracking();
    }

    function addRow(key) {
      const template = root.querySelector(`template[data-empty-form="${key}"]`);
      const list = root.querySelector(`[data-entry-list="${key}"]`);
      const total = root.querySelector(`#id_${key}-TOTAL_FORMS`);
      const limit =
        Number(root.querySelector(`#id_${key}-MAX_NUM_FORMS`)?.value) || 20;
      if (!template || !list || !total || Number(total.value) >= limit) {
        const feedback = root.querySelector("[data-structure-feedback]");
        if (feedback && total && Number(total.value) >= limit) {
          feedback.textContent = `The maximum is ${limit} entries here.`;
        }
        return false;
      }
      const markup = template.innerHTML.replaceAll("__prefix__", total.value);
      const rowTemplate = document.createElement("template");
      rowTemplate.innerHTML = markup.trim();
      list.append(rowTemplate.content.cloneNode(true));
      total.value = String(Number(total.value) + 1);
      const feedback = root.querySelector("[data-structure-feedback]");
      if (feedback) {
        feedback.textContent = "";
      }
      refresh();
      return true;
    }

    root.addEventListener("click", (event) => {
      const addButton = event.target.closest("[data-add-entry]");
      if (addButton) {
        event.preventDefault();
        addRow(addButton.dataset.addEntry);
        return;
      }
      const removeButton = event.target.closest("[data-remove-entry]");
      if (removeButton) {
        const row = removeButton.closest("[data-entry-row]");
        const section = removeButton.closest("[data-structure-section]");
        const key = section?.dataset.structureSection;
        const record = key
          ? {
              name: fieldValue(row, "name"),
              house: fieldValue(row, "house_name"),
              gender: fieldValue(row, "gender"),
            }
          : {};
        const feedback = root.querySelector("[data-structure-feedback]");
        if (
          key &&
          hasLinkedValues(key, record, linkedRows(key))
        ) {
          if (feedback) {
            feedback.textContent =
              "Remove the linked child records before removing this entry.";
          }
        } else if (markDeleted(row)) {
          if (feedback) {
            feedback.textContent = "";
          }
          refresh();
        }
      }
    });
    root.addEventListener("submit", (event) => {
      const button = event.submitter;
      if (button?.name?.startsWith("add_")) {
        event.preventDefault();
        addRow(button.name.slice(4));
      }
    });
    root.addEventListener("input", refresh);
    root.addEventListener("change", refresh);
    refresh();
  }

  global.OnboardingStructure = {
    basicClassNames,
    generatedNames,
    hasSecondaryLevel,
    findDuplicateGroups,
    hasLinkedValues,
    initialize,
    markDeleted,
    structureAvailability,
    uniqueBy,
  };
  const start = () => {
    initializeLevels(document.querySelector("[data-school-levels]"));
    initializeClassCounts(document.querySelector("[data-class-counts]"));
    initialize(document.querySelector("[data-structure-builder]"));
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  } else {
    start();
  }
})(window);
