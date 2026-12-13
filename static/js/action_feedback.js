(() => {
  const connectionStatus = document.querySelector("[data-connection-status]");
  if (connectionStatus && typeof navigator.onLine === "boolean") {
    const updateConnectionStatus = () => {
      connectionStatus.hidden = navigator.onLine;
    };

    updateConnectionStatus();
    window.addEventListener("online", updateConnectionStatus);
    window.addEventListener("offline", updateConnectionStatus);
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (
      event.defaultPrevented ||
      !form.matches("form[data-lock-submit]")
    ) {
      return;
    }
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }

    const submitter = event.submitter;
    if (submitter?.name) {
      const submittedValue = document.createElement("input");
      submittedValue.type = "hidden";
      submittedValue.name = submitter.name;
      submittedValue.value = submitter.value;
      submittedValue.dataset.submitLockValue = "true";
      form.append(submittedValue);
    }

    form.dataset.submitting = "true";
    form.setAttribute("aria-busy", "true");
    form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(
      (button) => {
        button.dataset.submitLockWasDisabled = String(button.disabled);
        button.disabled = true;
      },
    );
  });

  const resetSubmitLock = (root) => {
    const scope = root || document;
    scope
      .querySelectorAll('form[data-lock-submit][data-submitting="true"]')
      .forEach((form) => {
        delete form.dataset.submitting;
        form.removeAttribute("aria-busy");
        form.querySelectorAll("[data-submit-lock-value]").forEach((input) => {
          input.remove();
        });
        form
          .querySelectorAll("[data-submit-lock-was-disabled]")
          .forEach((button) => {
            button.disabled = button.dataset.submitLockWasDisabled === "true";
            delete button.dataset.submitLockWasDisabled;
          });
      });
  };

  window.addEventListener("pageshow", () => {
    resetSubmitLock(document);
  });
  [
    "htmx:after:request",
    "htmx:afterRequest",
    "htmx:response:error",
    "htmx:responseError",
  ].forEach((eventName) => {
    document.addEventListener(eventName, () => {
      resetSubmitLock(document);
    });
  });
})();
