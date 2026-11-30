// Fills latitude/longitude from the phone's GPS. Progressive enhancement: the form
// works without it (fields can be typed or left empty).
(function () {
  var button = document.querySelector("[data-fill-location]");
  var status = document.querySelector("[data-location-status]");
  if (!button) return;
  if (!("geolocation" in navigator)) { button.hidden = true; return; }
  button.addEventListener("click", function () {
    status.textContent = "…";
    navigator.geolocation.getCurrentPosition(function (pos) {
      document.getElementById("id_latitude").value = pos.coords.latitude.toFixed(6);
      document.getElementById("id_longitude").value = pos.coords.longitude.toFixed(6);
      status.textContent = "✓ " + pos.coords.latitude.toFixed(5) + ", " + pos.coords.longitude.toFixed(5);
    }, function () {
      status.textContent = "✗";
    }, { enableHighAccuracy: true, timeout: 15000 });
  });
})();
