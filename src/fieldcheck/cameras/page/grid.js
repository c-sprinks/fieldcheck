// The grid: up to three stills at a time, each camera at most every 2 seconds, and only while it is on the screen.

const STILLS_AT_ONCE = 3;
const STILL_EVERY_MS = 2000;

const tiles = new Map(); // camera id -> its tile
let isGridShown = false;

function showGrid(status) {
  isGridShown = status.stage === "grid";
  byId("grid").hidden = !isGridShown;
  if (!isGridShown) {
    return;
  }
  removeOldTiles(status.cams);
  for (const camera of status.cams) {
    if (!tiles.has(camera.id)) {
      tiles.set(camera.id, makeTile(camera.id));
    }
    showTile(tiles.get(camera.id), camera);
  }
}

function removeOldTiles(cameras) {
  const ids = new Set(cameras.map((camera) => camera.id));
  for (const [id, tile] of tiles) {
    if (!ids.has(id)) {
      tile.button.remove();
      if (tile.stillUrl) {
        URL.revokeObjectURL(tile.stillUrl);
      }
      tiles.delete(id);
    }
  }
}

function makeTile(id) {
  const tile = {
    button: document.createElement("button"),
    picture: document.createElement("i"),
    name: document.createElement("b"),
    address: document.createElement("span"),
    camera: null,
    stillUrl: "",
    hasStill: false,
    isAsking: false,
    askedAt: 0,
  };
  tile.button.append(tile.picture, tile.name, tile.address);
  tile.button.onclick = async () => {
    tile.button.disabled = true;
    try {
      await post("/pick", { id });
    } catch {
      // refresh() below shows that the Zero can't be reached.
    }
    tile.button.disabled = false;
    refresh();
  };
  byId("grid").append(tile.button);
  return tile;
}

function showTile(tile, camera) {
  tile.camera = camera;
  tile.name.textContent = camera.name;
  tile.address.textContent = camera.ip;
  if (!givesStills(camera)) {
    tile.picture.style.backgroundImage = "";
    tile.hasStill = false;
  }
  tile.picture.className = camera.state === "refused" || camera.state === "stuck" ? "no" : "";
  tile.picture.textContent = tile.hasStill ? "" : tileText(camera);
}

function givesStills(camera) {
  return camera.state === "ok" && camera.still;
}

function tileText(camera) {
  if (camera.state === "new") {
    return "Tap to log in";
  }
  if (camera.state === "checking") {
    return "Checking the login...";
  }
  if (camera.state === "ok") {
    return camera.still ? "Getting a picture..." : "No still picture. Tap to watch.";
  }
  return camera.note;
}

/** Keep asking for stills, one after the other. STILLS_AT_ONCE of these run side by side. */
async function keepAskingStills() {
  for (;;) {
    const tile = nextTile();
    if (tile) {
      await updateStill(tile);
    } else {
      await wait(250);
    }
  }
}

/** The tile that has waited longest for a new still, if one is due. */
function nextTile() {
  if (!isGridShown || document.hidden) {
    return undefined;
  }
  return [...tiles.values()]
    .filter((tile) => !tile.isAsking && givesStills(tile.camera) && Date.now() - tile.askedAt > STILL_EVERY_MS)
    .sort((one, other) => one.askedAt - other.askedAt)[0];
}

async function updateStill(tile) {
  tile.isAsking = true;
  tile.askedAt = Date.now();
  try {
    const answer = await fetch(`/pic?id=${tile.camera.id}`, { cache: "no-store" });
    if (answer.ok) {
      await showStill(tile, URL.createObjectURL(await answer.blob()));
    }
  } catch {
    await wait(500);
  }
  tile.isAsking = false;
}

/** Decoded before it is shown, so the tile doesn't flicker. */
async function showStill(tile, url) {
  const image = new Image();
  image.src = url;
  await image.decode();
  tile.picture.style.backgroundImage = `url(${url})`;
  tile.picture.textContent = "";
  if (tile.stillUrl) {
    URL.revokeObjectURL(tile.stillUrl);
  }
  tile.stillUrl = url;
  tile.hasStill = true;
}
