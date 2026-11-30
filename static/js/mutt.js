// Mutt admin console: show which photos were picked, and confirm removals.
(function () {
  var input = document.getElementById("photos");
  var picked = document.querySelector("[data-picked]");
  if (input && picked) {
    input.addEventListener("change", function () {
      var n = input.files.length;
      picked.textContent = n === 0 ? "" : n === 1 ? input.files[0].name : n + " photos selected";
    });
  }
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) event.preventDefault();
    var button = form.querySelector("button[type=submit]");
    if (!event.defaultPrevented && button && form.hasAttribute("data-upload")) {
      button.disabled = true;
      button.lastChild.textContent = " Uploading…";
    }
  });
})();

// Design page: changing the colour theme refreshes the four previews.
(function () {
  var form = document.querySelector("[data-design]");
  if (!form) return;
  form.addEventListener("change", function (event) {
    if (event.target.name !== "palette") return;
    form.querySelectorAll("iframe[data-template]").forEach(function (frame) {
      frame.src = form.dataset.previewUrl + "?template=" + frame.dataset.template + "&palette=" + event.target.value;
    });
  });
})();
