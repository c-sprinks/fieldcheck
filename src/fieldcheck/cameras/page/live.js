// Keeps the video going: after 7 seconds without a picture the other player gets its turn, and when the picture
// stands still for 4 seconds the same one starts again.

const NO_PICTURE_MS = 7000;
const FROZEN_MS = 4000;

let isLive = false; // the page shows the video, or is trying to
let currentRun = 0; // counts the calls of keepPlaying(): only the last one goes on
let stopPlayer = null;
let playback = {}; // how the video plays, for the Zero's log

function endPlayer() {
  if (stopPlayer) {
    stopPlayer();
    stopPlayer = null;
  }
}

function endLive() {
  isLive = false;
  currentRun++;
  endPlayer();
}

async function keepPlaying() {
  const run = ++currentRun;
  const isWanted = () => isLive && run === currentRun;
  let player = "webrtc";
  let misses = 0;

  isLive = true;
  playback = { frames: 0, longestGapMs: 0, restarts: -1, startedAt: Date.now() };
  while (isWanted()) {
    const attempt = startPlayer(player);
    const gaveNoPicture = await watchPlayer(attempt, isWanted);
    if (gaveNoPicture) {
      misses++;
      player = misses % 2 ? "mse" : "webrtc";
    }
    if (attempt.firstPictureMs) {
      misses = 0;
    } else {
      await wait(1000);
    }
  }
  if (run === currentRun) {
    endPlayer();
  }
}

/** Start one player and note when its pictures come in. */
function startPlayer(player) {
  endPlayer();
  playback.restarts++;
  const attempt = { startedAt: performance.now(), firstPictureMs: 0, lastPictureAt: 0 };
  byId("tag").textContent = playback.restarts ? "reconnecting" : "starting";
  stopPlayer = PLAYERS[player]();
  attempt.stop = stopPlayer;

  function onPicture() {
    if (stopPlayer !== attempt.stop) {
      return;
    }
    const now = performance.now();
    if (attempt.firstPictureMs) {
      noteGap(now - attempt.lastPictureAt);
    } else {
      attempt.firstPictureMs = now - attempt.startedAt;
      playback.firstPictureS = roundToTenth(attempt.firstPictureMs / 1000);
      playback.player = player;
      byId("tag").textContent = "LIVE";
    }
    attempt.lastPictureAt = now;
    playback.frames++;
    video.requestVideoFrameCallback(onPicture);
  }

  video.requestVideoFrameCallback(onPicture);
  startVideo();
  return attempt;
}

/** Wait until this player has to stop. Returns true when that is because it never gave a picture. */
async function watchPlayer(attempt, isWanted) {
  while (isWanted() && stopPlayer === attempt.stop) {
    await wait(500);
    if (document.hidden) {
      endPlayer();
      while (document.hidden && isWanted()) {
        await wait(500);
      }
      playback.longestGapMs = 0; // a phone in a pocket is not a fault of the video
      playback.restarts--;
      return false;
    }
    const now = performance.now();
    if (!attempt.firstPictureMs && now - attempt.startedAt > NO_PICTURE_MS) {
      return true;
    }
    if (attempt.firstPictureMs && now - attempt.lastPictureAt > FROZEN_MS) {
      noteGap(now - attempt.lastPictureAt);
      return false;
    }
  }
  return false;
}

function noteGap(milliseconds) {
  playback.longestGapMs = Math.max(playback.longestGapMs, milliseconds);
}

function roundToTenth(number) {
  return Number(number.toFixed(1));
}

/** Tell the Zero how the video really played, for its log. */
function reportPlayback() {
  if (!isLive || !playback.frames) {
    return;
  }
  post("/seen", {
    player: playback.player,
    seconds: Math.round((Date.now() - playback.startedAt) / 1000),
    first: playback.firstPictureS,
    frames: playback.frames,
    longest_gap: roundToTenth(playback.longestGapMs / 1000),
    restarts: playback.restarts,
    size: `${video.videoWidth}x${video.videoHeight}`,
  }).catch(() => {});
}
