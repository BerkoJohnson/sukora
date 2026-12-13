(() => {
  const form = document.getElementById("bulk-approve-form");
  const button = document.getElementById("bulk-approve-submit");
  if (!form || !button) return;

  const updateButtonState = () => {
    const hasSelection = Array.from(form.elements).some(
      (control) => control.name === "exeat_ids" && control.checked,
    );
    button.disabled = !hasSelection;
    button.style.opacity = hasSelection ? "" : "0.55";
    button.style.cursor = hasSelection ? "" : "not-allowed";
  };

  document.addEventListener("change", (event) => {
    if (event.target.name === "exeat_ids" && event.target.form === form) {
      updateButtonState();
    }
  });
  document.addEventListener("htmx:after:settle", updateButtonState);
  document.addEventListener("htmx:afterSettle", updateButtonState);
  updateButtonState();
})();
