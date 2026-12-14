(function () {
  function getUserScope() {
    const scope = (
      document.body &&
      document.body.dataset &&
      document.body.dataset.userScope
    ) || "anon";
    return `${window.location.host}:${scope}`;
  }

  function getDraftStorageKey(form) {
    const base = form.id || form.getAttribute("name") || form.action || window.location.pathname;
    const scope = form.dataset.currentStudentId
      ? `${base}:${form.dataset.currentStudentId}`
      : base;
    return `dirty-form-draft:${getUserScope()}:${scope}`;
  }

  function getFormSignature(form) {
    const entries = [];
    const formData = new FormData(form);
    for (const [name, value] of formData.entries()) {
      if (name === "csrfmiddlewaretoken") continue;
      if (typeof File !== "undefined" && value instanceof File) continue;
      entries.push([name, String(value)]);
    }
    return JSON.stringify(entries);
  }

  function serializeForm(form) {
    const payload = {};
    Array.from(form.elements).forEach(function (field) {
      if (!field.name || field.disabled) return;
      if (field.name === "csrfmiddlewaretoken") return;
      if (field.type === "submit" || field.type === "button" || field.type === "reset") return;
      if (field.type === "file") return;
      if (field.tagName === "SELECT" && field.multiple) {
        payload[field.name] = Array.from(field.selectedOptions || [])
          .map((option) => option.value);
        return;
      }
      const named = form.elements.namedItem(field.name);
      if (named && typeof RadioNodeList !== "undefined" && named instanceof RadioNodeList) {
        if (named.length !== undefined) {
          payload[field.name] = Array.from(named)
            .filter((control) => control.checked)
            .map((control) => control.value);
        } else if (field.checked) {
          payload[field.name] = [field.value];
        }
        return;
      }
      if (field.type === "checkbox" || field.type === "radio") {
        payload[field.name] = field.checked ? "checked" : "unchecked";
        return;
      }
      payload[field.name] = field.value;
    });
    return payload;
  }

  function dispatchDraftStateEvent(form, name, state) {
    form.dispatchEvent(
      new CustomEvent(name, {
        bubbles: true,
        detail: { state },
      }),
    );
  }

  function showToast(form, level, message) {
    if (form.dataset.draftToast !== "true") return;
    document.body.dispatchEvent(
      new CustomEvent("showToast", {
        detail: { level, message },
      }),
    );
  }

  function saveDraftState(form) {
    try {
      const state = {};
      dispatchDraftStateEvent(form, "draft-save", state);
      const payload = {
        savedAt: new Date().toISOString(),
        values: serializeForm(form),
        state,
      };
      localStorage.setItem(getDraftStorageKey(form), JSON.stringify(payload));
      form.dataset.dirty = "false";
      form.dataset.savedDraft = "true";
      showToast(form, "success", form.dataset.draftNotice || "Draft saved locally");
      return true;
    } catch (error) {
      console.warn("Draft save failed:", error);
      showToast(
        form,
        "error",
        "Draft could not be saved on this device. Check browser storage and try again.",
      );
      return false;
    }
  }

  function restoreDraftState(form) {
    try {
      const raw = localStorage.getItem(getDraftStorageKey(form));
      if (!raw) return false;
      const saved = JSON.parse(raw);
      const values = saved && saved.values ? saved.values : {};
      Object.entries(values).forEach(function ([name, value]) {
        if (name === "csrfmiddlewaretoken") return;
        const element = form.elements.namedItem(name);
        if (!element) return;
        if (element.multiple) {
          const selected = Array.isArray(value) ? value : [];
          Array.from(element.options || []).forEach(function (option) {
            option.selected = selected.includes(option.value);
          });
          return;
        }
        if (typeof RadioNodeList !== "undefined" && element instanceof RadioNodeList) {
          const selected = Array.isArray(value) ? value : [];
          Array.from(element).forEach(function (control) {
            if (control.type === "checkbox") {
              control.checked = selected.includes(control.value);
            } else if (control.type === "radio") {
              control.checked = selected.includes(control.value);
            }
          });
          return;
        }
        if (element.type === "checkbox" || element.type === "radio") {
          element.checked = value === "checked";
          return;
        }
        element.value = value;
      });
      dispatchDraftStateEvent(
        form,
        "draft-restore",
        saved && saved.state && typeof saved.state === "object" ? saved.state : {},
      );
      form.dataset.savedDraft = "true";
      return true;
    } catch (error) {
      console.warn("Draft restore failed:", error);
      return false;
    }
  }

  function clearDraftState(form) {
    try {
      localStorage.removeItem(getDraftStorageKey(form));
    } catch (error) {
      console.warn("Draft clear failed:", error);
    }
    form.dataset.savedDraft = "false";
  }

  document.addEventListener("DOMContentLoaded", function () {
    const forms = document.querySelectorAll("form[data-dirty-form]");

    forms.forEach(function (form) {
      const message =
        form.dataset.dirtyMessage || "You have unsaved changes. Leave this page without saving?";
      let initialSignature = getFormSignature(form);
      let isDirty = false;

      if (form.dataset.restoreDraft !== "false") {
        restoreDraftState(form);
        initialSignature = getFormSignature(form);
      }

      const updateDirtyState = function () {
        isDirty = getFormSignature(form) !== initialSignature;
        form.dataset.dirty = isDirty ? "true" : "false";
      };

      const clearDirtyState = function () {
        isDirty = false;
        form.dataset.dirty = "false";
        initialSignature = getFormSignature(form);
      };

      const saveDraftButton = form.querySelector("[data-save-draft]");
      if (saveDraftButton) {
        saveDraftButton.addEventListener("click", function (event) {
          event.preventDefault();
          if (saveDraftState(form)) clearDirtyState();
        });
      }

      const exitDialog = form.querySelector("[data-draft-exit-dialog]");
      if (exitDialog) {
        let pendingNavigation = null;
        const saveAndLeaveButton = exitDialog.querySelector("[data-draft-exit-save]");
        const discardAndLeaveButton = exitDialog.querySelector("[data-draft-exit-discard]");
        const stayButton = exitDialog.querySelector("[data-draft-exit-stay]");
        const leaveForPendingNavigation = function () {
          const destination = pendingNavigation;
          pendingNavigation = null;
          if (destination) window.location.assign(destination);
        };
        const closeExitDialog = function () {
          if (exitDialog.open) exitDialog.close();
        };

        if (saveAndLeaveButton) {
          saveAndLeaveButton.addEventListener("click", function () {
            if (!saveDraftState(form)) return;
            clearDirtyState();
            closeExitDialog();
            leaveForPendingNavigation();
          });
        }
        if (discardAndLeaveButton) {
          discardAndLeaveButton.addEventListener("click", function () {
            clearDraftState(form);
            clearDirtyState();
            closeExitDialog();
            leaveForPendingNavigation();
          });
        }
        if (stayButton) {
          stayButton.addEventListener("click", function () {
            pendingNavigation = null;
            closeExitDialog();
          });
        }
        exitDialog.addEventListener("cancel", function () {
          pendingNavigation = null;
        });

        document.addEventListener(
          "click",
          function (event) {
            const target = event.target;
            const link = target && typeof target.closest === "function"
              ? target.closest("a")
              : null;
            if (!link || link.closest("[data-no-dirty-check]") || !isDirty) return;
            const href = typeof link.getAttribute === "function"
              ? link.getAttribute("href")
              : link.href;
            if (
              !href ||
              href.startsWith("#") ||
              link.target === "_blank" ||
              (typeof link.hasAttribute === "function" && link.hasAttribute("download"))
            ) {
              return;
            }

            event.preventDefault();
            event.stopImmediatePropagation();
            pendingNavigation = link.href;
            if (typeof exitDialog.showModal === "function") {
              exitDialog.showModal();
            } else if (window.confirm(message)) {
              if (!saveDraftState(form)) return;
              clearDirtyState();
              leaveForPendingNavigation();
            }
          },
          true,
        );
      } else {
        form.addEventListener("click", function (event) {
          const link = event.target.closest("a");
          if (!link || link.closest("[data-no-dirty-check]") || !isDirty) {
            return;
          }

          const shouldLeave = window.confirm(message);
          if (!shouldLeave) {
            event.preventDefault();
            event.stopPropagation();
          }
        });
      }

      form.addEventListener("input", updateDirtyState);
      form.addEventListener("change", updateDirtyState);
      form.addEventListener("reset", function () {
        setTimeout(function () {
          clearDirtyState();
          clearDraftState(form);
        }, 0);
      });
      form.addEventListener("submit", function () {
        clearDirtyState();
        clearDraftState(form);
      });

      window.addEventListener("beforeunload", function (event) {
        if (!isDirty) return;
        event.preventDefault();
        event.returnValue = message;
      });
    });
  });
})();
