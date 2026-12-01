// Ask before sending a form, in a window in the middle of the page.
// Usage: <form data-confirm="Question?"> ; the button that was clicked gives
// the confirm button its label. (Browsers decide where window.confirm() shows
// up, so it is only used where <dialog> isn't supported.)
(function () {
  var dialog = document.createElement("dialog");
  dialog.className = "confirm";
  var question = document.createElement("p");
  question.id = "confirm-question";
  dialog.setAttribute("aria-labelledby", question.id);
  var actions = document.createElement("div");
  actions.className = "actions";
  var cancel = document.createElement("button");
  cancel.type = "button";
  cancel.textContent = "Cancel";
  cancel.autofocus = true; // so a stray Enter doesn't confirm
  var ok = document.createElement("button");
  ok.type = "button";
  actions.append(ok, cancel);
  dialog.append(question, actions);
  document.body.appendChild(dialog);

  var pending = null; // the form waiting for an answer

  cancel.addEventListener("click", function () {
    dialog.close();
  });
  // Also runs when the window is closed with Esc.
  dialog.addEventListener("close", function () {
    pending = null;
  });
  ok.addEventListener("click", function () {
    var form = pending;
    dialog.close();
    if (form) {
      pending = null;
      form.submit(); // doesn't ask again: submit() triggers no submit event
    }
  });

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!dialog.showModal) {
        if (!window.confirm(form.dataset.confirm)) event.preventDefault();
        return;
      }
      event.preventDefault();
      pending = form;
      // textContent: an item name in the question can never run as code.
      question.textContent = form.dataset.confirm;
      ok.textContent = event.submitter ? event.submitter.textContent : "OK";
      dialog.showModal();
    });
  });
})();
