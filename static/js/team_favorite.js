(() => {
  const button = document.getElementById("teamFavorite");
  if (!button) return;

  const star = button.querySelector("[data-favorite-star]");
  const status = document.getElementById("teamFavoriteStatus");
  const item = { sport: button.dataset.sport, team_id: button.dataset.teamId, label: button.dataset.label };
  let account = null;
  let saved = false;
  let ready = false;
  let saving = false;
  let revision = 0;

  function matches(candidate) {
    return candidate.sport === item.sport && candidate.team_id === item.team_id;
  }

  function render() {
    button.setAttribute("aria-pressed", String(saved));
    button.setAttribute("aria-label", (saved ? "Unfavorite " : "Favorite ") + item.label);
    button.disabled = saving;
    star.textContent = saved ? "★" : "☆";
  }

  function message(text) {
    status.textContent = text;
    status.hidden = !text;
  }

  async function load() {
    if (saving) return;
    const request = ++revision;
    button.disabled = true;
    try {
      const response = await fetch("/api/account/session", { cache: "no-store" });
      if (!response.ok) throw new Error("Could not load session");
      const { user } = await response.json();
      if (request !== revision) return;
      account = user;
      const favorites = account ? (await requestFavorites(account)).favorites : [];
      if (request !== revision) return;
      saved = favorites.some(matches);
      ready = true;
      message("");
    } catch {
      if (request !== revision) return;
      ready = false;
      message("Couldn’t load favorites. Tap the star to retry.");
    }
    button.hidden = false;
    render();
  }

  button.addEventListener("click", async () => {
    if (!ready) {
      await load();
      return;
    }
    if (!account) {
      message("Sign in from the scoreboard to save favorites.");
      return;
    }
    saving = true;
    const previous = saved;
    saved = !saved;
    message("");
    render();
    try {
      const updated = await writeAccountFavorite(account, item, saved);
      saved = updated.saved;
      publishFavoriteChange(account, updated);
    } catch {
      saved = previous;
      message("Couldn’t save favorite. Tap the star to retry.");
    } finally {
      saving = false;
      render();
    }
  });

  favoritesChannel?.addEventListener("message", ({ data }) => {
    if (!account?.id || data?.accountId !== account.id || !data.item || !matches(data.item) || saving) return;
    revision++;
    saved = data.item.saved;
    ready = true;
    button.hidden = false;
    render();
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) load();
  });
  load();
})();
