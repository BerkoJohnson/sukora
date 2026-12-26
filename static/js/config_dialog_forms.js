// Save a pop-up form without leaving the page, so a mistake never loses what
// was typed. Used by forms marked `data-dialog-form`; the answers come from
// core/dialog_forms.py. Without this script the forms submit normally.
(() => {
  const LOST_CONNECTION =
    "We could not save this. Check your connection and try again. Nothing you typed has been lost.";
  const NOT_ALLOWED = "You do not have permission to save this.";
  const NOT_SAVED =
    "We could not save this. Please try again. Nothing you typed has been lost.";

  const saving = new Map();

  function clearErrors(form) {
    form.querySelector("[data-dialog-form-errors]")?.remove();
  }

  function showErrors(form, errors) {
    clearErrors(form);
    const box = document.createElement("div");
    box.dataset.dialogFormErrors = "";
    box.setAttribute("role", "alert");
    box.tabIndex = -1;
    box.className =
      "border-b border-rose-500/40 bg-rose-950/60 px-6 py-3 text-xs text-rose-100 focus:outline-none";
    const title = document.createElement("p");
    title.className = "font-semibold";
    title.textContent = "This has not been saved yet. Please check:";
    const list = document.createElement("ul");
    list.className = "mt-1 list-disc space-y-0.5 pl-4";
    errors.forEach((error) => {
      const item = document.createElement("li");
      item.textContent = error;
      list.append(item);
    });
    box.append(title, list);
    form.prepend(box);
    box.focus();
    box.scrollIntoView({ block: "nearest" });
  }

  function release(form) {
    const state = saving.get(form);
    if (!state) return;
    saving.delete(form);
    form.removeAttribute("aria-busy");
    state.buttons.forEach((button) => {
      button.disabled = false;
    });
  }

  async function readAnswer(response) {
    const type = response.headers.get("Content-Type") || "";
    if (type.includes("application/json")) {
      const answer = await response.json();
      if (answer.redirect || answer.errors?.length) return answer;
    }
    // Something other than the form answered, such as the sign-in page.
    if (response.ok && response.redirected) return { redirect: response.url };
    return { errors: [response.status === 403 ? NOT_ALLOWED : NOT_SAVED] };
  }

  async function save(form, submitter) {
    const body = new FormData(form);
    if (submitter?.name) body.append(submitter.name, submitter.value);
    const state = {
      closed: false,
      buttons: Array.from(form.querySelectorAll('[type="submit"]')).filter(
        (button) => !button.disabled,
      ),
    };
    saving.set(form, state);
    state.buttons.forEach((button) => {
      button.disabled = true;
    });
    form.setAttribute("aria-busy", "true");

    let answer;
    try {
      answer = await readAnswer(
        await fetch(form.action, {
          method: "POST",
          body,
          credentials: "same-origin",
          headers: { Accept: "application/json", "X-Dialog-Form": "1" },
        }),
      );
    } catch {
      answer = { errors: [LOST_CONNECTION] };
    }

    if (answer.redirect) {
      window.location.assign(answer.redirect);
      return;
    }
    release(form);
    if (state.closed) {
      // The pop-up may now be showing another record.
      document.body.dispatchEvent(
        new CustomEvent("showToast", {
          detail: { level: "error", message: answer.errors.join(" ") },
        }),
      );
      return;
    }
    form.dataset.dirty = "true";
    showErrors(form, answer.errors);
  }

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || !form.matches("form[data-dialog-form]")) return;
    event.preventDefault();
    if (saving.has(form)) return;
    save(form, event.submitter);
  });

  // "close" does not bubble, so listen on the way down.
  document.addEventListener(
    "close",
    (event) => {
      event.target.querySelectorAll?.("form[data-dialog-form]").forEach((form) => {
        clearErrors(form);
        const state = saving.get(form);
        if (state) state.closed = true;
      });
    },
    true,
  );

  // Coming back with the browser's Back button restores the page as it was.
  window.addEventListener("pageshow", () => {
    Array.from(saving.keys()).forEach(release);
  });
})();
