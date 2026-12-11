// Warn before leaving a page with unsaved form changes (needs confirm.js).
// Usage: <form data-unsaved-guard> ; add data-start-dirty when the form was
// re-shown after a rejected save (its values are on screen but not stored).
// A submit button with data-disable-until-changed can only be clicked while
// the form has unsaved changes; one with data-disable-until-complete only
// while every required field has a value. After a rejected save, both wait
// until something is changed: the same values would be rejected again.
// (Without JavaScript they are always enabled, and the server's own checks
// apply in any case.)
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

    function sameAsRejected() {
      return form.hasAttribute("data-start-dirty") && snapshot() === initial;
    }

    function updateButtons() {
      untilChanged.forEach(function (button) {
        button.disabled = !isDirty() || sameAsRejected();
      });
      untilComplete.forEach(function (button) {
        button.disabled = !isComplete() || sameAsRejected();
      });
    }

    form.addEventListener("input", updateButtons);
    form.addEventListener("change", updateButtons);
    updateButtons();
    form.setAttribute("data-buttons-ready", ""); // ends the greyed-out look (base.html)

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

    // Leaving through the app's own links and buttons (nav, Cancel, Log out):
    // ask in the app's window in the middle of the page (confirm.js).
    function askBeforeLeaving(leave) {
      window.askToConfirm(
        "Leave without saving? Your changes will be lost.", "Leave", "Stay",
        function () {
          submitting = true; // so the browser doesn't ask a second time
          leave();
        }
      );
    }

    document.addEventListener("click", function (event) {
      var link = event.target.closest && event.target.closest("a[href]");
      // Ctrl/Shift/middle click opens a new tab: this page stays as it is.
      if (!link || submitting || !isDirty() || link.target === "_blank" ||
          event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) {
        return;
      }
      event.preventDefault();
      askBeforeLeaving(function () {
        window.location.href = link.href;
      });
    });

    document.addEventListener("submit", function (event) {
      var other = event.target;
      if (other === form || submitting || !isDirty()) return;
      event.preventDefault();
      askBeforeLeaving(function () {
        other.submit();
      });
    });

    // Anything else (browser Back, refresh, closing the tab): only the
    // browser's own question is possible, and pages can't move or style it.
    window.addEventListener("beforeunload", function (event) {
      if (!submitting && isDirty()) {
        event.preventDefault();
        event.returnValue = ""; // required by some browsers to show the dialog
      }
    });
  });
})();
