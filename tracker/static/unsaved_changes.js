// Warn before leaving a page with unsaved form changes.
// Usage: <form data-unsaved-guard> ; add data-start-dirty when the form was
// re-shown after a rejected save (its values are on screen but not stored).
// A submit button with data-disable-until-changed can only be clicked while
// the form has unsaved changes; one with data-disable-until-complete only
// while every required field has a value. (Without JavaScript they are always
// enabled, and the server's own checks apply in any case.)
(function () {
  document.querySelectorAll("form[data-unsaved-guard]").forEach(function (form) {
    function snapshot() {
      return new URLSearchParams(new FormData(form)).toString();
    }

    var initial = snapshot();
    var submitting = false;
    var untilChanged = form.querySelectorAll("button[data-disable-until-changed]");
    var untilComplete = form.querySelectorAll("button[data-disable-until-complete]");
    var required = form.querySelectorAll("[required]");

    function isDirty() {
      return form.hasAttribute("data-start-dirty") || snapshot() !== initial;
    }

    function isComplete() {
      return Array.from(required).every(function (field) {
        return field.value.trim() !== "";
      });
    }

    function updateButtons() {
      untilChanged.forEach(function (button) {
        button.disabled = !isDirty();
      });
      untilComplete.forEach(function (button) {
        button.disabled = !isComplete();
      });
    }

    form.addEventListener("input", updateButtons);
    form.addEventListener("change", updateButtons);
    updateButtons();

    // Coming back with the Back button can restore typed values.
    window.addEventListener("pageshow", function () {
      submitting = false;
      updateButtons();
    });

    form.addEventListener("submit", function () {
      submitting = true;
    });

    // Automatic logout must not be held up by the warning (idle_logout.js).
    window.addEventListener("idle-logout", function () {
      submitting = true;
    });

    window.addEventListener("beforeunload", function (event) {
      if (!submitting && isDirty()) {
        event.preventDefault();
        event.returnValue = ""; // required by some browsers to show the dialog
      }
    });
  });
})();
