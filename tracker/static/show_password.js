// An eye button in every password field, to show or hide what was typed.
// The password is hidden again before the form is sent (so the browser never
// saves it as ordinary text) and when the page is shown again after Back.
// Without JavaScript the fields simply stay hidden.
(function () {
  var EYE = '<path d="M1.5 12S5.5 5 12 5s10.5 7 10.5 7-4 7-10.5 7S1.5 12 1.5 12z"/>' +
            '<circle cx="12" cy="12" r="3"/>';
  var EYE_CROSSED = EYE + '<path d="M3 3l18 18"/>';

  function icon(paths) {
    return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"' +
           ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
           paths + "</svg>";
  }

  var toggles = [];

  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    var wrapper = document.createElement("span");
    wrapper.className = "password-field";
    input.parentNode.insertBefore(wrapper, input);
    wrapper.appendChild(input);

    var button = document.createElement("button");
    button.type = "button"; // never submits the form
    button.className = "show-password";
    button.setAttribute("aria-controls", input.id);
    wrapper.appendChild(button);

    function show(visible) {
      input.type = visible ? "text" : "password";
      button.setAttribute("aria-pressed", visible ? "true" : "false");
      button.setAttribute("aria-label", visible ? "Hide password" : "Show password");
      button.title = visible ? "Hide password" : "Show password";
      button.innerHTML = icon(visible ? EYE_CROSSED : EYE);
    }

    button.addEventListener("click", function () {
      show(input.type === "password");
    });
    if (input.form) {
      input.form.addEventListener("submit", function () { show(false); });
    }
    show(false);
    toggles.push(show);
  });

  window.addEventListener("pageshow", function () {
    toggles.forEach(function (show) { show(false); });
  });
})();
