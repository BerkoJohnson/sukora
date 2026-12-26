(function () {
  let currentClickEvent = null;
  let lastTriggerElement = null;
  let activeAnchoredDialog = null;
  let activeAnchorElement = null;
  let openedOnEvent = null;

  function resolveDialog(reference) {
    if (reference && reference.nodeName === "DIALOG") return reference;
    if (typeof reference !== "string" || !reference.trim()) {
      console.error("A modal dialog target is required.");
      return null;
    }

    const selector = reference.trim();
    const dialog = selector.charAt(0) === "#"
      ? document.getElementById(selector.slice(1))
      : document.getElementById(selector);
    if (!dialog || dialog.nodeName !== "DIALOG") {
      console.error("Modal dialog not found:", reference);
      return null;
    }
    return dialog;
  }

  function hasUnsavedChanges(dialog) {
    return Array.from(dialog.querySelectorAll("form")).some(
      (form) => form.dataset.dirty === "true",
    );
  }

  const UNSAVED_MESSAGE =
    "You have unsaved changes. If you leave this form now, your entered data will be lost.";

  function discardChanges(dialog) {
    dialog.querySelectorAll("form").forEach((form) => {
      form.dataset.dirty = "false";
    });
  }

  // Returns true when the dialog may close now. Otherwise the shared
  // confirmation dialog is asking, and closes this dialog if the user accepts.
  function confirmClose(dialog) {
    if (!hasUnsavedChanges(dialog)) return true;
    if (document.getElementById("shared-confirm-dialog")) {
      const source = {
        dataset: { confirmTitle: "Unsaved changes", confirmButton: "Discard changes" },
      };
      openConfirmDialog(source, UNSAVED_MESSAGE, () => {
        discardChanges(dialog);
        close(dialog, { force: true });
      });
      return false;
    }
    const accepted = window.confirm(UNSAVED_MESSAGE);
    if (accepted) discardChanges(dialog);
    return accepted;
  }

  function isConfirmDialogOpen() {
    const dialog = document.getElementById("shared-confirm-dialog");
    return Boolean(dialog && dialog.open);
  }

  function isCompactDialog(dialog) {
    if (!dialog) return false;
    if (dialog.dataset && dialog.dataset.modalCompact !== undefined) return true;
    return typeof dialog.hasAttribute === "function" && dialog.hasAttribute("data-modal-compact");
  }

  function getModalPositionMode() {
    const fromDataset =
      typeof document !== "undefined" &&
      document.documentElement &&
      document.documentElement.dataset &&
      document.documentElement.dataset.modalPositionMode;
    if (fromDataset === "centered" || fromDataset === "popover") {
      return fromDataset;
    }
    try {
      const saved =
        typeof window !== "undefined" &&
        window.localStorage &&
        typeof window.localStorage.getItem === "function"
          ? window.localStorage.getItem("modalPositionMode")
          : null;
      if (saved === "centered" || saved === "popover") return saved;
    } catch (_err) {
      // Ignore storage access errors
    }
    return "centered";
  }

  function isDesktopViewport() {
    const width =
      typeof window !== "undefined" && typeof window.innerWidth === "number"
        ? window.innerWidth
        : 1024;
    return width >= 640;
  }

  function positionAnchoredDialog(dialog, anchor) {
    if (!dialog || !anchor || typeof anchor.getBoundingClientRect !== "function") return;
    if (dialog.style) {
      dialog.style.maxWidth = "min(28rem, calc(100vw - 1.5rem))";
    }
    const vw = typeof window.innerWidth === "number" ? window.innerWidth : 1024;
    const vh = typeof window.innerHeight === "number" ? window.innerHeight : 768;
    const pad = 12;
    const gap = 8;

    const anchorRect = anchor.getBoundingClientRect();
    const dialogRect =
      typeof dialog.getBoundingClientRect === "function"
        ? dialog.getBoundingClientRect()
        : { width: 420, height: 260 };

    const width = Math.min(dialogRect.width || 420, Math.max(200, vw - pad * 2));
    const height = dialogRect.height || 260;

    let left = anchorRect.left > vw / 2
      ? anchorRect.right - width
      : anchorRect.left;
    left = Math.max(pad, Math.min(left, vw - width - pad));

    let top = anchorRect.bottom + gap;
    if (top + height > vh - pad && anchorRect.top > vh - anchorRect.bottom) {
      top = anchorRect.top - gap - height;
    }
    top = Math.max(pad, Math.min(top, Math.max(pad, vh - height - pad)));

    if (dialog.style) {
      dialog.style.left = Math.round(left) + "px";
      dialog.style.top = Math.round(top) + "px";
    }
  }

  function clearAnchoredState(dialog) {
    if (!dialog) return;
    if (dialog.dataset) {
      delete dialog.dataset.modalAnchored;
    }
    if (typeof dialog.removeAttribute === "function") {
      dialog.removeAttribute("data-modal-anchored");
    }
    if (dialog.style) {
      dialog.style.left = "";
      dialog.style.top = "";
      dialog.style.maxWidth = "";
    }
    if (activeAnchoredDialog === dialog) {
      activeAnchoredDialog = null;
      activeAnchorElement = null;
      openedOnEvent = null;
    }
  }

  function open(reference, options) {
    const dialog = resolveDialog(reference);
    if (!dialog || dialog.open) return dialog;

    const anchor = (options && options.anchor) || lastTriggerElement;
    const usePopover =
      !(options && options.centered) &&
      isCompactDialog(dialog) &&
      getModalPositionMode() === "popover" &&
      isDesktopViewport() &&
      Boolean(
        anchor &&
        typeof anchor.getBoundingClientRect === "function" &&
        typeof dialog.show === "function",
      );

    if (usePopover) {
      if (activeAnchoredDialog && activeAnchoredDialog !== dialog && activeAnchoredDialog.open) {
        close(activeAnchoredDialog);
        if (activeAnchoredDialog && activeAnchoredDialog.open) return dialog;
      }
      if (dialog.dataset) dialog.dataset.modalAnchored = "true";
      if (typeof dialog.setAttribute === "function") {
        dialog.setAttribute("data-modal-anchored", "true");
      }
      dialog.show();
      positionAnchoredDialog(dialog, anchor);
      activeAnchoredDialog = dialog;
      activeAnchorElement = anchor;
      openedOnEvent = currentClickEvent;
      return dialog;
    }

    clearAnchoredState(dialog);
    dialog.showModal();
    return dialog;
  }

  function close(reference, options) {
    const dialog = resolveDialog(reference);
    if (!dialog || !dialog.open) return dialog;
    if (!(options && options.force) && !confirmClose(dialog)) return dialog;
    dialog.close();
    clearAnchoredState(dialog);
    return dialog;
  }

  function resolveSwapTarget(event) {
    const rawTarget =
      event.detail?.target ??
      event.detail?.ctx?.target ??
      event.target;
    if (typeof rawTarget === "string") {
      const selector = rawTarget.trim();
      if (!selector) return null;
      return (
        (typeof document.querySelector === "function" &&
          document.querySelector(selector)) ||
        selector
      );
    }
    return rawTarget || null;
  }

  function matchesTarget(target, selector) {
    if (!target || !selector) return false;
    if (typeof target === "string") {
      return target.trim() === selector.trim();
    }
    return Boolean(
      (typeof target.matches === "function" && target.matches(selector)) ||
      (typeof target.closest === "function" && target.closest(selector)),
    );
  }

  function captureTrigger(event) {
    // Do not clear this in a microtask: on a real click those run between
    // listeners, before the page's own handler has opened its dialog.
    currentClickEvent = event;
    const target = event.target;
    if (!target || typeof target.closest !== "function") return;
    const trigger = target.closest("button, a, [role='button'], summary, [data-modal-open]");
    if (trigger) {
      const parentDialog = typeof trigger.closest === "function" ? trigger.closest("dialog") : null;
      if (!parentDialog || !parentDialog.open) {
        lastTriggerElement = trigger;
      }
    }
  }

  function isInsideDialog(dialog, target) {
    if (!dialog || !target) return false;
    if (target === dialog) return true;
    if (typeof dialog.contains === "function") return dialog.contains(target);
    return Boolean(
      dialog.id &&
      typeof target.closest === "function" &&
      target.closest("#" + dialog.id),
    );
  }

  let pendingConfirmAction = null;

  function openConfirmDialog(source, message, onConfirm) {
    const dialog = document.getElementById("shared-confirm-dialog");
    if (!dialog) {
      if (window.confirm(message)) onConfirm();
      return;
    }
    const titleEl = document.getElementById("shared-confirm-title");
    const msgEl = document.getElementById("shared-confirm-message");
    const acceptEl = document.getElementById("shared-confirm-accept");
    if (titleEl) {
      titleEl.textContent = (source && source.dataset && source.dataset.confirmTitle) || "Confirm Action";
    }
    if (msgEl) {
      msgEl.textContent = message;
    }
    if (acceptEl) {
      acceptEl.textContent = (source && source.dataset && source.dataset.confirmButton) || "Confirm";
    }
    pendingConfirmAction = onConfirm;
    open(dialog, { anchor: source });
  }

  function handleConfirmSubmit(event) {
    const form = event.target;
    if (!form || !form.dataset || !form.dataset.confirmMessage) return;
    if (form.dataset.confirmBypass === "1") {
      delete form.dataset.confirmBypass;
      return;
    }
    event.preventDefault();
    openConfirmDialog(form, form.dataset.confirmMessage, () => {
      form.dataset.confirmBypass = "1";
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
      } else {
        form.submit();
      }
    });
  }

  function handleClick(event) {
    const target = event.target;
    if (!target) return;

    const acceptButton = typeof target.closest === "function"
      ? target.closest("#shared-confirm-accept")
      : null;
    if (acceptButton) {
      const action = pendingConfirmAction;
      pendingConfirmAction = null;
      const confirmDialog = document.getElementById("shared-confirm-dialog");
      if (confirmDialog) close(confirmDialog, { force: true });
      if (typeof action === "function") action();
      if (currentClickEvent === event) currentClickEvent = null;
      return;
    }

    const confirmTrigger = typeof target.closest === "function"
      ? target.closest("[data-confirm-message]")
      : null;
    if (confirmTrigger && confirmTrigger.nodeName !== "FORM") {
      if (confirmTrigger.dataset.confirmBypass === "1") {
        delete confirmTrigger.dataset.confirmBypass;
      } else {
        event.preventDefault();
        event.stopPropagation();
        openConfirmDialog(confirmTrigger, confirmTrigger.dataset.confirmMessage, () => {
          confirmTrigger.dataset.confirmBypass = "1";
          confirmTrigger.click();
        });
        if (currentClickEvent === event) currentClickEvent = null;
        return;
      }
    }

    const openButton = typeof target.closest === "function"
      ? target.closest("[data-modal-open]")
      : null;
    if (openButton) {
      open(openButton.dataset.modalOpen, { anchor: openButton });
      if (event === openedOnEvent) openedOnEvent = null;
      if (currentClickEvent === event) currentClickEvent = null;
      return;
    }

    const closeButton = typeof target.closest === "function"
      ? target.closest("[data-modal-close], [data-close-config-modal]")
      : null;
    if (closeButton) {
      const closeTarget = closeButton.dataset.modalClose
        || (typeof closeButton.closest === "function" && closeButton.closest("dialog"));
      close(closeTarget);
      if (currentClickEvent === event) currentClickEvent = null;
      return;
    }

    // Clicks on the confirmation dialog are not clicks outside the popover below it.
    const isOnConfirmDialog = isConfirmDialogOpen() &&
      isInsideDialog(document.getElementById("shared-confirm-dialog"), target);
    if (activeAnchoredDialog && activeAnchoredDialog.open && !isOnConfirmDialog) {
      if (event === openedOnEvent) {
        openedOnEvent = null;
        if (currentClickEvent === event) currentClickEvent = null;
        return;
      }
      if (!isInsideDialog(activeAnchoredDialog, target)) {
        close(activeAnchoredDialog);
        if (currentClickEvent === event) currentClickEvent = null;
        return;
      }
    }

    if (currentClickEvent === event) currentClickEvent = null;

    if (
      target.nodeName === "DIALOG" &&
      !(target.dataset && target.dataset.modalAnchored === "true")
    ) {
      close(target);
    }
  }

  function handleKeydown(event) {
    // Escape belongs to the confirmation dialog while it is on top.
    if (isConfirmDialogOpen()) return;
    if (event.key === "Escape" && activeAnchoredDialog && activeAnchoredDialog.open) {
      if (typeof event.preventDefault === "function") event.preventDefault();
      close(activeAnchoredDialog);
      return;
    }
    if (event.key !== "Escape") return;
    // Browsers force a modal dialog shut on a repeated Escape, whatever its
    // cancel event says, so ask about unsaved changes before that happens.
    const dirtyDialog = Array.from(document.querySelectorAll("dialog[open]")).find(hasUnsavedChanges);
    if (dirtyDialog) {
      event.preventDefault();
      close(dirtyDialog);
    }
  }

  function handleDialogClose(event) {
    if (event.target && event.target.nodeName === "DIALOG") {
      if (event.target.id === "shared-confirm-dialog") {
        pendingConfirmAction = null;
      }
      clearAnchoredState(event.target);
    }
  }

  function handleResize() {
    if (activeAnchoredDialog && activeAnchoredDialog.open && activeAnchorElement) {
      positionAnchoredDialog(activeAnchoredDialog, activeAnchorElement);
    }
  }

  function handleCustomEvent(event) {
    document.querySelectorAll("dialog[data-modal-close-on-event]").forEach((dialog) => {
      if (dialog.dataset.modalCloseOnEvent === event.type) {
        close(dialog, { force: true });
        if (dialog.dataset.modalReloadOnEvent === event.type) {
          window.requestAnimationFrame(() => window.location.reload());
        }
      }
    });
  }

  function handleSwap(event) {
    const swapTarget = resolveSwapTarget(event);
    document.querySelectorAll("dialog[data-modal-open-on-swap]").forEach((dialog) => {
      if (matchesTarget(swapTarget, dialog.dataset.modalOpenOnSwap)) {
        open(dialog);
      }
    });
  }

  function handleCancel(event) {
    if (!confirmClose(event.target)) event.preventDefault();
  }

  function openOnLoad() {
    document.querySelectorAll("dialog[data-modal-auto-open]").forEach(open);
  }

  let initialized = false;
  function initialize() {
    if (initialized) return;
    initialized = true;
    document.querySelectorAll("dialog[data-modal-close-on-event]").forEach((dialog) => {
      const eventName = dialog.dataset.modalCloseOnEvent;
      if (eventName) document.addEventListener(eventName, handleCustomEvent);
    });
    openOnLoad();
  }

  window.ModalController = Object.freeze({ open, close });

  document.addEventListener("click", captureTrigger, true);
  document.addEventListener("click", handleClick);
  document.addEventListener("submit", handleConfirmSubmit, true);
  document.addEventListener("keydown", handleKeydown);
  document.addEventListener("close", handleDialogClose, true);
  document.addEventListener("cancel", handleCancel, true);
  document.addEventListener("htmx:afterSwap", handleSwap);
  document.addEventListener("htmx:after:swap", handleSwap);
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("resize", handleResize);
  }
  document.addEventListener("DOMContentLoaded", initialize);
  if (document.readyState !== "loading") initialize();
})();
