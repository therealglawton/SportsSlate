(() => {
  const filters = document.getElementById("rankingsFilters");
  if (!filters) return;

  filters.addEventListener("change", (event) => {
    if (event.target.name === "sport") {
      const poll = filters.elements.namedItem("poll");
      if (poll) poll.disabled = true;
    }
    filters.requestSubmit();
  });
  filters.querySelector('button[type="submit"]').hidden = true;
})();
