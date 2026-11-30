// AI Website Studio: wait for the AI, open previews, quick suggestions.
(function () {
  var pending = document.querySelector("[data-pending-url]");
  if (pending) {
    var poll = function () {
      fetch(pending.dataset.pendingUrl, { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (d) { if (d.status !== "PENDING") { window.location.reload(); } else { setTimeout(poll, 2000); } })
        .catch(function () { setTimeout(poll, 4000); });
    };
    setTimeout(poll, 1500);
  }
  var log = document.querySelector(".chat__log");
  if (log) { log.scrollTop = log.scrollHeight; }

  var box = document.querySelector("#id_instruction");
  document.querySelectorAll("[data-suggest]").forEach(function (b) {
    b.addEventListener("click", function () { box.value = b.dataset.suggest; box.focus(); });
  });
  if (box) {
    box.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { box.form.requestSubmit(); }
    });
  }

  var dialog = document.querySelector("dialog.viewer");
  if (!dialog) return;
  var frame = dialog.querySelector("iframe"), wrap = dialog.querySelector(".viewer__frame");
  var title = dialog.querySelector("[data-viewer-title]"), applyForm = dialog.querySelector("form");
  document.querySelectorAll("[data-preview]").forEach(function (b) {
    b.addEventListener("click", function () {
      frame.src = b.dataset.preview; title.textContent = b.dataset.title;
      applyForm.action = b.dataset.apply; wrap.classList.remove("is-mobile");
      dialog.showModal();
    });
  });
  dialog.querySelectorAll("[data-device]").forEach(function (b) {
    b.addEventListener("click", function () { wrap.classList.toggle("is-mobile", b.dataset.device === "mobile"); });
  });
  dialog.querySelector("[data-close]").addEventListener("click", function () { dialog.close(); frame.src = "about:blank"; });
})();
