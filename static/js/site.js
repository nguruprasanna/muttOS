// Mobile menu toggle for public mutt websites (progressive enhancement).
(function () {
  var btn = document.querySelector("[data-menu-toggle]");
  var nav = document.getElementById("site-nav");
  if (!btn || !nav) return;
  btn.addEventListener("click", function () {
    var open = nav.classList.toggle("is-open");
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });
})();
