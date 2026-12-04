(async () => {
  const bar = document.getElementById("accountBar");
  if (!bar || bar.hidden) return;

  const button = document.getElementById("accountAction");
  const identity = document.getElementById("accountIdentity");
  const status = document.getElementById("accountStatus");
  const current = new URL(window.location.href);
  const result = current.searchParams.get("account");
  let user = null;
  let needsRetry = false;

  if (result) {
    current.searchParams.delete("account");
    window.history.replaceState(window.history.state, "", current.pathname + current.search + current.hash);
    status.textContent = result === "unavailable"
      ? "Accounts are temporarily unavailable."
      : "Google sign-in didn’t finish. Please try again.";
  }

  function renderSession(session) {
    needsRetry = false;
    user = session.user;
    identity.hidden = !user;
    identity.textContent = user ? user.email : "";
    button.textContent = user ? "Sign out" : "Sign in with Google";
    if (typeof setFavoritesAccount === "function") setFavoritesAccount(user);
  }

  async function loadSession() {
    try {
      const response = await fetch("/api/account/session", { cache: "no-store" });
      if (!response.ok) throw new Error("Could not load account");
      renderSession(await response.json());
    } catch {
      needsRetry = true;
      button.textContent = "Retry account";
      status.textContent = "Account status is temporarily unavailable.";
    }
  }

  await loadSession();
  button.hidden = false;
  button.addEventListener("click", async () => {
    status.textContent = "";
    if (!needsRetry && !user) {
      window.location.assign("/api/account/login");
      return;
    }
    button.disabled = true;
    try {
      if (needsRetry) {
        await loadSession();
      } else {
        const response = await fetch("/api/account/logout", { method: "POST" });
        if (!response.ok) throw new Error("Could not sign out");
        renderSession(await response.json());
      }
    } catch {
      status.textContent = "Sign-out didn’t finish. Please try again.";
    } finally {
      button.disabled = false;
    }
  });
})();
