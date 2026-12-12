// QR scan for "place or device" (step 2.2). Uses the browser's BarcodeDetector when available;
// otherwise the button stays hidden and the list / free text is used.
(function () {
  var button = document.querySelector("[data-qr-scan]");
  var video = document.getElementById("qr-video");
  if (!button || !video || !("BarcodeDetector" in window) || !navigator.mediaDevices) return;
  button.hidden = false;
  button.addEventListener("click", function (event) {
    event.preventDefault();
    var detector = new window.BarcodeDetector({ formats: ["qr_code"] });
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }).then(function (stream) {
      video.srcObject = stream;
      video.hidden = false;
      video.play();
      var tick = function () {
        detector.detect(video).then(function (codes) {
          if (codes.length) {
            stream.getTracks().forEach(function (t) { t.stop(); });
            var value = codes[0].rawValue || "";
            try { value = new URL(value).searchParams.get("place") || value; } catch (e) { /* plain text */ }
            window.location.search = "?place=" + encodeURIComponent(value.slice(0, 200));
          } else {
            requestAnimationFrame(tick);
          }
        });
      };
      tick();
    });
  });
})();
