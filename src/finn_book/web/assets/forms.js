// Enter in a field submits its form: the closest [data-submit] names the button.
document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing || event.repeat) return;
  const field = event.target;
  if (!(field instanceof HTMLInputElement) || ["checkbox", "radio", "file"].includes(field.type)) return;
  const form = field.closest("[data-submit]");
  const button = form && document.getElementById(form.dataset.submit);
  if (!button || button.disabled) return;
  event.preventDefault();
  // Let the value just typed reach Dash before the click reads it.
  setTimeout(() => button.click(), 0);
});
