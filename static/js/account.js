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
  const alertsSection = document.getElementById("accountAlerts");
  const alertBoxes = alertsSection ? [...alertsSection.querySelectorAll("input[data-alert]")] : [];
  const alertsStatus = document.getElementById("accountAlertsStatus");
  const alertTest = document.getElementById("accountAlertTest");
  // The iPhone app offers Sign in with Apple and Google on its own sign-in screen.
  const inNativeApp = document.documentElement?.dataset?.nativeApp === "ios";
  const pushBridge = globalThis.webkit?.messageHandlers?.sportsSlatePush;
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

  // The iPhone app keeps its notification token on the page (dataset.pushDevice) and
  // announces new ones with a "sportsslate:push" event.
  function pushDevice() {
    const token = document.documentElement?.dataset?.pushDevice;
    return token ? { token, environment: document.documentElement.dataset.pushEnvironment || "production" } : null;
  }

  async function registerPushDevice(device = pushDevice()) {
    if (!device || !currentUser) return;
    try {
      await fetch("/api/account/push/devices", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(device),
      });
    } catch {
      // The app registers again the next time it opens.
    }
  }

  function askForPushPermission() {
    return new Promise((resolve) => {
      const timer = setTimeout(() => finish("unavailable"), 20000);
      function finish(result) {
        clearTimeout(timer);
        document.removeEventListener("sportsslate:push", onPush);
        resolve(result);
      }
      function onPush(event) {
        finish(event.detail?.status === "granted" ? "granted" : "denied");
      }
      document.addEventListener("sportsslate:push", onPush);
      try {
        pushBridge.postMessage("request");
      } catch {
        finish("unavailable");
      }
    });
  }

  document.addEventListener("sportsslate:push", (event) => {
    const { status: pushStatus, token, environment } = event.detail || {};
    if (pushStatus === "granted" && token) registerPushDevice({ token, environment: environment || "production" });
  });

  function setAlertBoxes(settings) {
    for (const box of alertBoxes) box.checked = Boolean(settings?.[box.dataset.alert]);
  }

  async function loadAlerts() {
    if (!alertsSection || !inNativeApp || !pushBridge || !currentUser) return;
    try {
      const response = await fetch("/api/account/alerts", {
        cache: "no-store", headers: { "X-SportsSlate-Account": currentUser.id },
      });
      if (!response.ok) throw new Error("Could not load alerts");
      const settings = await response.json();
      if (!settings.available) return;
      setAlertBoxes(settings);
      alertsSection.hidden = false;
    } catch {
      alertsSection.hidden = true;
    }
  }

  for (const box of alertBoxes) {
    box.addEventListener("change", async () => {
      alertsStatus.textContent = "";
      for (const other of alertBoxes) other.disabled = true;
      try {
        if (box.checked && (await askForPushPermission()) !== "granted") {
          box.checked = false;
          alertsStatus.textContent = "Notifications are off for SportsSlate. Turn them on in iPhone Settings › Notifications › SportsSlate.";
          return;
        }
        const settings = Object.fromEntries(alertBoxes.map((item) => [item.dataset.alert, item.checked]));
        const response = await fetch("/api/account/alerts", {
          method: "PUT",
          headers: { "Content-Type": "application/json", "X-SportsSlate-Account": currentUser?.id || "" },
          body: JSON.stringify(settings),
        });
        if (!response.ok) throw new Error("Could not save alerts");
        setAlertBoxes(await response.json());
      } catch {
        box.checked = !box.checked;
        alertsStatus.textContent = "Your alerts weren’t saved. Please try again.";
      } finally {
        for (const other of alertBoxes) other.disabled = false;
      }
    });
  }

  alertTest?.addEventListener("click", async () => {
    alertTest.disabled = true;
    alertsStatus.textContent = "Sending…";
    try {
      if ((await askForPushPermission()) !== "granted") {
        alertsStatus.textContent = "Notifications are off for SportsSlate. Turn them on in iPhone Settings › Notifications › SportsSlate.";
        return;
      }
      const response = await fetch("/api/account/alerts/test", {
        method: "POST", headers: { "X-SportsSlate-Account": currentUser?.id || "" },
      });
      if (response.status === 429) {
        alertsStatus.textContent = "Wait a moment before sending another test.";
        return;
      }
      if (!response.ok) throw new Error("Could not send test");
      const { sent } = await response.json();
      alertsStatus.textContent = sent ? "Test alert sent. It should arrive in a few seconds."
        : "The test alert couldn’t be delivered. Please try again later.";
    } catch {
      alertsStatus.textContent = "The test alert couldn’t be sent. Please try again.";
    } finally {
      alertTest.disabled = false;
    }
  });

  profileAction.addEventListener("click", () => {
    setMenuOpen(false);
    setDeleteConfirming(false);
    if (deleteStatus) deleteStatus.textContent = "";
    if (alertsStatus) alertsStatus.textContent = "";
    profile.showModal();
    loadAlerts();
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
    if (user && inNativeApp) registerPushDevice();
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
      const device = inNativeApp ? pushDevice() : null;
      const response = await fetch("/api/account/logout", device ? {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_token: device.token }),
      } : { method: "POST" });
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
