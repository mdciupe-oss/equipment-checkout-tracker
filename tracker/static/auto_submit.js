// Filters that apply as soon as a choice is made: <form data-auto-submit>.
// Without JavaScript, the form's own button (in <noscript>) does the same.
(function () {
  document.querySelectorAll("form[data-auto-submit]").forEach(function (form) {
    form.addEventListener("change", function () {
      form.submit();
    });
  });
})();
