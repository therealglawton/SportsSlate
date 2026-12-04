if (window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true) {
  const viewport = document.querySelector('meta[name="viewport"]');
  if (viewport) {
    viewport.content += ",maximum-scale=1,user-scalable=no";
  }
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/service-worker.js").catch((error) => {
    console.warn("SportsSlate offline support could not start.", error);
  });
}
