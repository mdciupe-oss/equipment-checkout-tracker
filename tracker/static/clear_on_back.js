// Empty forms marked data-clear-on-back when the browser shows a stored copy
// of the page (e.g. after pressing Back), so typed passwords don't reappear.
// The server already asks browsers not to store these pages; this covers
// browsers that store them anyway.
window.addEventListener("pageshow", function (event) {
  if (!event.persisted) return;
  document.querySelectorAll("form[data-clear-on-back]").forEach(function (form) {
    form.querySelectorAll("input:not([type=hidden])").forEach(function (input) {
      input.value = "";
    });
  });
});
