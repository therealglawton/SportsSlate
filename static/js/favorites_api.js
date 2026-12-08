const favoritesChannel = typeof BroadcastChannel === "function"
  ? new BroadcastChannel(globalThis.busySaturday ? "busySaturday_favorites" : "sportsSlate_favorites") : null;

async function requestFavorites(account, options = {}) {
  const headers = { ...options.headers };
  if (account?.id) headers["X-SportsSlate-Account"] = account.id;
  const response = await fetch("/api/account/favorites", { cache: "no-store", ...options, headers });
  if (!response.ok) throw new Error("Could not access favorites");
  return response.json();
}

function writeAccountFavorite(account, item, saved) {
  return requestFavorites(account, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...item, saved }),
  });
}

function publishFavoriteChange(account, item) {
  if (account?.id) favoritesChannel?.postMessage({ accountId: account.id, item });
}
