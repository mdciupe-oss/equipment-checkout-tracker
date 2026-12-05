// A question in a window in the middle of the page, instead of the browser's
// own pop-up (browsers decide where window.confirm() shows up, so it is only
// used where <dialog> isn't supported).
//
// - Forms: <form data-confirm="Question?"> asks before sending; the button
//   that was clicked gives the confirm button its label.
// - Scripts: window.askToConfirm(question, okLabel, cancelLabel, onConfirm).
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
  cancel.autofocus = true; // so a stray Enter doesn't confirm
  var ok = document.createElement("button");
  ok.type = "button";
  actions.append(ok, cancel);
  dialog.append(question, actions);
  document.body.appendChild(dialog);

  var onConfirm = null; // what to do if the answer is yes

  cancel.addEventListener("click", function () {
    dialog.close();
  });
  // Also runs when the window is closed with Esc.
  dialog.addEventListener("close", function () {
    onConfirm = null;
  });
  ok.addEventListener("click", function () {
    var action = onConfirm;
    onConfirm = null;
    dialog.close();
    if (action) action();
  });

  window.askToConfirm = function (text, okLabel, cancelLabel, action) {
    if (!dialog.showModal) {
      if (window.confirm(text)) action();
      return;
    }
    onConfirm = action;
    // textContent: an item name in the question can never run as code.
    question.textContent = text;
    ok.textContent = okLabel;
    cancel.textContent = cancelLabel;
    dialog.showModal();
  };

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      window.askToConfirm(
        form.dataset.confirm,
        event.submitter ? event.submitter.textContent : "OK",
        "Cancel",
        function () {
          form.submit(); // doesn't ask again: submit() triggers no submit event
        }
      );
    });
  });
})();
