(() => {
  const backLink = document.getElementById("detailBack");

  const handoffKey = "sportsSlate_detailNavigation";
  const stateKey = "sportsSlateDetail";
  const current = () => location.pathname + location.search;
  const saved = () => history.state?.[stateKey] || {};
  const save = (value) => history.replaceState({ ...history.state, [stateKey]: { ...saved(), ...value } }, "");

  try {
    const handoff = JSON.parse(sessionStorage.getItem(handoffKey));
    sessionStorage.removeItem(handoffKey);
    if (backLink && handoff?.target === current() && handoff.source === document.referrer && !saved().back) {
      save({ back: handoff.back });
    }
  } catch {
    // Native browser history is available even when session storage is disabled.
  }

  let back = saved().back;
  if (!back && backLink?.hasAttribute("data-detail-game-return")) {
    const sameEntry = document.referrer === backLink.href && history.length > 1;
    back = { url: backLink.getAttribute("href"), label: "Back to game", steps: sameEntry ? 1 : null };
    save({ back });
  }
  if (!back && backLink && location.pathname.startsWith("/teams/")) {
    const referrer = new URL(document.referrer || "/", location.origin);
    const parentLabel = { "/standings": "Back to Standings", "/rankings": "Back to Rankings" }[referrer.pathname];
    if (referrer.origin === location.origin && parentLabel) {
      back = { url: referrer.pathname + referrer.search, label: parentLabel, steps: null };
      save({ back });
    }
  }
  if (back && backLink) {
    backLink.href = back.url;
    document.getElementById("detailBackLabel").textContent = back.label;
    backLink.hidden = false;
  }

  function ordinaryClick(event) {
    return !event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey
      && !event.shiftKey && !event.altKey;
  }

  function rememberScroll() {
    save({ scroll: [window.scrollX, window.scrollY] });
  }

  document.addEventListener("click", (event) => {
    if (!ordinaryClick(event)) return;
    const link = event.target.closest("a");
    if (!link) return;
    if (link === backLink) {
      event.preventDefault();
      if (back?.steps && history.length > back.steps) {
        history.go(-back.steps);
      } else if (!back && document.referrer === link.href && history.length > 1) {
        history.back();
      } else {
        location.replace(link.href);
      }
      return;
    }
    if (!link.hasAttribute("data-detail-tab") && !link.hasAttribute("data-detail-parent")) return;
    const target = new URL(link.href);
    if (target.origin !== location.origin) return;
    if (target.pathname + target.search === current() || link.getAttribute("aria-current") === "page") {
      event.preventDefault();
      return;
    }

    const parent = link.dataset.detailParent;
    const team = document.getElementById("main").dataset.detailTeam;
    const nextBack = parent ? {
      url: current(),
      label: { roster: "Back to Roster", standings: "Back to Standings", rankings: "Back to Rankings" }[parent] || "Back to " + team,
      steps: 1,
    } : back && { ...back, steps: back.steps === null ? null : back.steps + 1 };
    if (!nextBack) return;
    rememberScroll();
    try {
      sessionStorage.setItem(handoffKey, JSON.stringify({
        source: location.origin + current(), target: target.pathname + target.search, back: nextBack,
      }));
    } catch {
      // Let the link navigate normally when session storage is unavailable.
    }
  });

  window.addEventListener("pagehide", rememberScroll);
  window.addEventListener("pageshow", (event) => {
    const restored = event.persisted || performance.getEntriesByType("navigation")[0]?.type === "back_forward";
    const scroll = saved().scroll;
    if (restored && scroll) requestAnimationFrame(() => window.scrollTo(...scroll));
  });
})();
