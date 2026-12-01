// Leave the page when the person has been inactive too long, and tell the
// server about activity it can't see (typing, moving the mouse).
// The server makes the decision; this only keeps the screen in step with it.
// Usage: <body data-idle-seconds="900" data-ping-url="...">, when logged in.
(function () {
  var limit = Number(document.body.dataset.idleSeconds) * 1000;
  if (!limit) return;

  var KEY = "lastActivity"; // shared, so activity in one tab counts for all
  var PING_EVERY = Math.min(10000, limit / 10);
  var WARN_BEFORE = Math.min(60000, limit / 3);
  var MARGIN = 2000; // so the server has certainly reached the limit too
  var last = Date.now();
  var lastPing = Date.now(); // loading the page counted as activity
  var leaving = false;
  var warning = null;

  function lastActivity() {
    try {
      return Math.max(last, Number(localStorage.getItem(KEY)) || 0);
    } catch (e) {
      return last;
    }
  }

  function recordActivity() {
    last = Date.now();
    try {
      localStorage.setItem(KEY, String(last));
    } catch (e) { /* private window: this tab only */ }
  }

  function leave() {
    if (leaving) return;
    leaving = true;
    // Unsaved changes must not keep the page open (see unsaved_changes.js).
    window.dispatchEvent(new Event("idle-logout"));
    // The server sees the inactivity and redirects to the login page.
    window.location.replace(window.location.pathname + window.location.search);
  }

  function showWarning(show) {
    if (show && !warning) {
      warning = document.createElement("p");
      warning.className = "idle-warning";
      warning.setAttribute("role", "alert");
      warning.textContent = "You'll be logged out soon because of inactivity, and " +
        "unsaved changes will be lost. Press a key or move the mouse to stay logged in.";
      document.body.appendChild(warning);
    } else if (!show && warning) {
      warning.remove();
      warning = null;
    }
  }

  function check() {
    var idle = Date.now() - lastActivity();
    if (idle > limit + MARGIN) {
      leave();
    } else {
      showWarning(idle > limit - WARN_BEFORE);
    }
  }

  function onActivity() {
    if (Date.now() - lastActivity() > limit) {
      check(); // too late, e.g. the computer was asleep
      return;
    }
    recordActivity();
    showWarning(false);
    if (Date.now() - lastPing >= PING_EVERY) {
      lastPing = Date.now();
      fetch(document.body.dataset.pingUrl, { cache: "no-store" }).then(function (response) {
        if (response.status === 401) leave();
      }).catch(function () { /* offline: the next click will tell */ });
    }
  }

  recordActivity();
  ["keydown", "input", "mousemove", "mousedown", "touchstart", "scroll"].forEach(function (name) {
    window.addEventListener(name, onActivity, { passive: true });
  });
  document.addEventListener("visibilitychange", check);
  setInterval(check, Math.min(5000, limit / 10));
})();
