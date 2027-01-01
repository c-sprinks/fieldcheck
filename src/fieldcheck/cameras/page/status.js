// Asks the Zero for its status every few seconds and shows it.

const STATUS_TIMEOUT_MS = 5000;
const STAGE_TEXTS = {
  nothing: "Plug the Zero into a camera.",
  looking: "Looking for a camera...",
  none: "No camera found yet. It may still be starting up. Still looking...",
  checking: "Checking the login...",
};

let shownStatus = ""; // the last one, as text

/** The page was changed by hand, so show the next status even when it is the same as the last one. */
function showNextStatusAgain() {
  shownStatus = "";
}

function showStatus(status) {
  showGrid(status);
  const text = JSON.stringify(status);
  if (text === shownStatus) {
    return;
  }
  shownStatus = text;
  showHeading(status);
  byId("both").hidden = status.stage !== "live";
  showFacts(status);
  showMessage(status);
  showLoginForm(status);
  showButtons(status);
  startOrEndVideo(status.stage);
}

function showHeading(status) {
  const isGrid = status.stage === "grid";
  byId("name").textContent = isGrid ? `${status.cams.length} cameras` : status.name || "Cameras";
  byId("ip").textContent = status.ip || "";
}

function showMessage(status) {
  byId("say").hidden = ["live", "login", "grid"].includes(status.stage);
  byId("say").textContent = status.msg || STAGE_TEXTS[status.stage] || "";
}

function showButtons(status) {
  const { stage } = status;
  const hasGrid = status.cams.length > 1;
  byId("forget").hidden = stage !== "live";
  byId("back").hidden = !hasGrid || stage === "grid" || stage === "checking" || !status.id;
  byId("again").hidden = ["checking", "nothing", "looking", "busy"].includes(stage);
  byId("again").disabled = Boolean(status.finding);
  byId("again").textContent = status.finding || "Look for more cameras";
}

function startOrEndVideo(stage) {
  if (stage === "live" && !isLive) {
    keepPlaying();
  } else if (stage !== "live" && isLive) {
    endLive();
  }
}

async function refresh() {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), STATUS_TIMEOUT_MS);
  try {
    const answer = await fetch("/status", { signal: abort.signal, cache: "no-store" });
    if (answer.status === 401) {
      location.reload();
      return;
    }
    const zero = await answer.json();
    zeroClockOffsetMs = zero.now * 1000 - Date.now();
    showStatus(zero.camera);
    byId("foot").textContent = `Zero: ${zero.wifi || "no Wi-Fi"}, battery ${zero.battery || "?"}%`;
    byId("lost").hidden = true;
  } catch {
    byId("lost").hidden = false;
  } finally {
    clearTimeout(timer);
  }
}

async function keepRefreshing() {
  for (;;) {
    await refresh();
    await wait(isLive ? 3000 : 1500);
  }
}
