(async () => {
  const bar = document.getElementById("accountBar");
  if (!bar || bar.hidden) return;

  const toggle = document.getElementById("accountToggle");
  const menu = document.getElementById("accountMenu");
  const glyph = document.getElementById("accountGlyph");
  const initial = document.getElementById("accountInitial");
  const identity = document.getElementById("accountIdentity");
  const signIn = document.getElementById("accountAction");
  const signOut = document.getElementById("accountSignOut");
  const profileAction = document.getElementById("accountProfileAction");
  const profile = document.getElementById("accountProfile");
  const profileEmail = document.getElementById("accountProfileEmail");
  const status = document.getElementById("accountStatus");
  const profileProvider = document.getElementById("accountProfileProvider");
  const deleteStart = document.getElementById("accountDelete");
  const deleteConfirm = document.getElementById("accountDeleteConfirm");
  const deleteCancel = document.getElementById("accountDeleteCancel");
  const deleteFinal = document.getElementById("accountDeleteConfirmButton");
  const deleteStatus = document.getElementById("accountDeleteStatus");
  // The iPhone app offers Sign in with Apple and Google on its own sign-in screen.
  const inNativeApp = document.documentElement?.dataset?.nativeApp === "ios";
  let currentUser = null;
  let needsRetry = false;

  function setMenuOpen(open, restoreFocus = false) {
    menu.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) {
      const firstAction = [signIn, profileAction, signOut].find((button) => !button.hidden && !button.disabled);
      firstAction?.focus({ preventScroll: true });
    } else if (restoreFocus) {
      toggle.focus({ preventScroll: true });
    }
  }

  toggle.addEventListener("click", () => setMenuOpen(menu.hidden));
  document.addEventListener("pointerdown", (event) => {
    if (!menu.hidden && !bar.contains(event.target)) setMenuOpen(false);
  });
  document.addEventListener("focusout", (event) => {
    if (!menu.hidden && bar.contains(event.target) && event.relatedTarget && !bar.contains(event.relatedTarget)) {
      setMenuOpen(false);
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !menu.hidden) {
      event.preventDefault();
      setMenuOpen(false, true);
    }
  });

  function setDeleteConfirming(confirming) {
    if (!deleteStart) return;
    deleteStart.hidden = confirming;
    deleteConfirm.hidden = !confirming;
    if (confirming) deleteCancel.focus({ preventScroll: true });
  }

  profileAction.addEventListener("click", () => {
    setMenuOpen(false);
    setDeleteConfirming(false);
    if (deleteStatus) deleteStatus.textContent = "";
    profile.showModal();
  });
  profile.addEventListener("close", () => toggle.focus({ preventScroll: true }));

  deleteStart?.addEventListener("click", () => setDeleteConfirming(true));
  deleteCancel?.addEventListener("click", () => {
    setDeleteConfirming(false);
    deleteStart.focus({ preventScroll: true });
  });
  deleteFinal?.addEventListener("click", async () => {
    deleteFinal.disabled = deleteCancel.disabled = true;
    deleteStatus.textContent = "Deleting your account…";
    try {
      const response = await fetch("/api/account/delete", {
        method: "POST",
        headers: currentUser?.id ? { "X-SportsSlate-Account": currentUser.id } : {},
      });
      if (!response.ok) throw new Error("Could not delete account");
      renderSession(await response.json());
      profile.close?.();
      status.textContent = "Your account was deleted.";
    } catch {
      deleteStatus.textContent = "Your account wasn’t deleted. Please try again.";
    } finally {
      deleteFinal.disabled = deleteCancel.disabled = false;
    }
  });

  const current = new URL(window.location.href);
  const result = current.searchParams.get("account");
  const returnMessage = result === "unavailable" ? "Accounts are temporarily unavailable."
    : result ? "Google sign-in didn’t finish. Please try again." : "";
  if (result) {
    current.searchParams.delete("account");
    window.history.replaceState(window.history.state, "", current.pathname + current.search + current.hash);
    setMenuOpen(true);
  }

  function renderSession({ user }) {
    const email = user?.email || "";
    currentUser = user || null;
    needsRetry = false;
    identity.hidden = !user;
    identity.textContent = email;
    profileEmail.textContent = email;
    if (profileProvider) {
      const names = { apple: "Apple", google: "Google" };
      const providers = user?.providers?.length ? user.providers : [user?.provider === "apple" ? "apple" : "google"];
      profileProvider.textContent = providers.map((provider) => names[provider] || provider).join(" and ");
    }
    initial.textContent = email.slice(0, 1).toUpperCase();
    initial.hidden = !email;
    glyph.hidden = Boolean(email);
    toggle.setAttribute("aria-label", user ? "Account, signed in" : "Account");
    signIn.textContent = inNativeApp ? "Sign in" : "Sign in with Google";
    signIn.hidden = Boolean(user);
    profileAction.hidden = signOut.hidden = !user;
    if (typeof setFavoritesAccount === "function") setFavoritesAccount(user);
    if (typeof setScoreboardPreferencesAccount === "function") setScoreboardPreferencesAccount(user);
  }

  async function loadSession(message = "") {
    status.textContent = message || "Checking account…";
    try {
      const response = await fetch("/api/account/session", {
        cache: "no-store", signal: globalThis.AbortSignal?.timeout?.(12000),
      });
      if (!response.ok) throw new Error("Could not load account");
      renderSession(await response.json());
      status.textContent = message;
    } catch {
      needsRetry = true;
      signIn.textContent = "Retry account";
      signIn.hidden = false;
      status.textContent = "Account status is temporarily unavailable.";
      if (typeof showLivePreferencesError === "function") showLivePreferencesError();
    }
  }

  document.addEventListener("sportsslate:refresh-account", () => loadSession());

  signIn.addEventListener("click", async () => {
    if (!needsRetry) {
      window.location.assign("/api/account/login");
      return;
    }
    signIn.disabled = true;
    await loadSession();
    signIn.disabled = false;
    if (!menu.hidden) (signIn.hidden ? profileAction : signIn).focus({ preventScroll: true });
  });

  signOut.addEventListener("click", async () => {
    signOut.disabled = true;
    status.textContent = "";
    try {
      const response = await fetch("/api/account/logout", { method: "POST" });
      if (!response.ok) throw new Error("Could not sign out");
      renderSession(await response.json());
      setMenuOpen(false, true);
    } catch {
      status.textContent = "Sign-out didn’t finish. Please try again.";
    } finally {
      signOut.disabled = false;
    }
  });

  await loadSession(returnMessage);
})();
