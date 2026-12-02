// Show <time datetime="2026-12-01T14:03:00Z"> in the viewer's own time zone.
// Without JavaScript the page shows the UTC time.
(function () {
  function two(n) {
    return String(n).padStart(2, "0");
  }
  document.querySelectorAll("time[datetime]").forEach(function (element) {
    var t = new Date(element.getAttribute("datetime"));
    if (isNaN(t)) return;
    element.title = element.textContent;
    element.textContent = t.getFullYear() + "-" + two(t.getMonth() + 1) + "-" + two(t.getDate()) +
      " " + two(t.getHours()) + ":" + two(t.getMinutes()) + ":" + two(t.getSeconds());
  });
})();
