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

// Photo & video viewer. Thumbnails are plain links (they work without JavaScript);
// here they open in a full-screen viewer with previous/next, keyboard and swipe.
(function () {
  var dialog = document.getElementById("lightbox");
  if (!dialog || typeof dialog.showModal !== "function") return;
  var media = dialog.querySelector("[data-media]");
  var caption = dialog.querySelector("[data-caption]");
  var count = dialog.querySelector("[data-count]");
  var items = [];
  var index = 0;

  function show(i) {
    index = (i + items.length) % items.length;
    var link = items[index];
    media.textContent = "";
    if (link.dataset.youtube) {
      var frame = document.createElement("iframe");
      frame.src = "https://www.youtube-nocookie.com/embed/" + encodeURIComponent(link.dataset.youtube) + "?autoplay=1&rel=0";
      frame.title = link.dataset.caption || "Video";
      frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
      frame.referrerPolicy = "strict-origin-when-cross-origin";
      media.appendChild(frame);
    } else {
      var img = document.createElement("img");
      img.src = link.dataset.full || link.href;
      var thumb = link.querySelector("img");
      img.alt = thumb ? thumb.alt : "";
      media.appendChild(img);
    }
    caption.textContent = link.dataset.caption || "";
    count.textContent = items.length > 1 ? (index + 1) + " / " + items.length : "";
    dialog.classList.toggle("lightbox--single", items.length < 2);
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest("[data-gallery] a");
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    items = Array.prototype.slice.call(document.querySelectorAll("[data-gallery] a"));
    show(items.indexOf(link));
    dialog.showModal();
  });
  dialog.querySelector("[data-close]").addEventListener("click", function () { dialog.close(); });
  dialog.querySelector("[data-prev]").addEventListener("click", function () { show(index - 1); });
  dialog.querySelector("[data-next]").addEventListener("click", function () { show(index + 1); });
  dialog.addEventListener("close", function () { media.textContent = ""; }); // stops a playing video
  dialog.addEventListener("click", function (event) { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("keydown", function (event) {
    if (event.key === "ArrowLeft") show(index - 1);
    if (event.key === "ArrowRight") show(index + 1);
  });
  var startX = null;
  dialog.addEventListener("touchstart", function (e) { startX = e.touches[0].clientX; }, { passive: true });
  dialog.addEventListener("touchend", function (e) {
    if (startX === null) return;
    var dx = e.changedTouches[0].clientX - startX;
    if (Math.abs(dx) > 50) show(index + (dx < 0 ? 1 : -1));
    startX = null;
  });
})();
