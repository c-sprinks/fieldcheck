// The camera's facts beside the video. Its clock is compared with the phone's, which is the one to trust.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const TIME_UNITS = [
  [31557600, "year"],
  [86400, "day"],
  [3600, "hour"],
  [60, "minute"],
  [1, "second"],
];
const RIGHT_WITHIN_S = 10;
const HALF_HOUR_S = 1800; // time zones are whole half hours apart
const MOST_ZONES_APART_S = 14 * 3600;

let cameraFacts = null; // null = not known yet
let zeroClockOffsetMs = 0; // the Zero's clock minus the phone's

function showFacts(camera) {
  cameraFacts = camera.info;
  if (camera.stage !== "live") {
    return;
  }
  const rows = [
    factRow("Brand", factText("brand")),
    factRow("Model", factText("model")),
    factRow("Address", camera.ip),
    factRow("MAC", camera.mac ? camera.mac.toUpperCase() : "not known"),
    factRow("Firmware", factText("firmware")),
    factRow("Clock", "", "ck"),
  ];
  byId("info").replaceChildren(...rows);
  showClock();
}

function factText(name) {
  if (!cameraFacts) {
    return "...";
  }
  return cameraFacts[name] || "not given";
}

function factRow(name, text, id = "") {
  const row = document.createElement("div");
  const term = document.createElement("dt");
  const value = document.createElement("dd");
  term.textContent = name;
  value.textContent = text;
  if (id) {
    value.id = id;
  }
  row.append(term, value);
  return row;
}

/** The camera's clock and how far it is off. Runs every second. */
function showClock() {
  const place = byId("ck");
  if (!place) {
    return;
  }
  if (!cameraFacts) {
    place.textContent = "...";
    return;
  }
  const hasLocalTime = cameraFacts.local_off != null;
  const hasUtcTime = cameraFacts.utc_off != null;
  if (!hasLocalTime && !hasUtcTime) {
    place.textContent = "not given";
    return;
  }

  // The offsets were measured against the Zero's clock.
  const now = Date.now();
  const zeroNow = now + zeroClockOffsetMs;
  const utcErrorS = hasUtcTime ? Math.round((zeroNow + cameraFacts.utc_off * 1000 - now) / 1000) : null;
  const note = document.createElement("small");
  if (hasLocalTime) {
    const phoneLocalNow = now - new Date(now).getTimezoneOffset() * 60000;
    const cameraNow = zeroNow + cameraFacts.local_off * 1000;
    const errorS = Math.round((cameraNow - phoneLocalNow) / 1000);
    place.textContent = dateText(cameraNow);
    note.className = clockClass(errorS);
    note.textContent = clockNote(errorS) + zoneHint(errorS, utcErrorS);
  } else {
    place.textContent = `${dateText(zeroNow + cameraFacts.utc_off * 1000)}\u00a0UTC`;
    note.className = clockClass(utcErrorS);
    note.textContent = clockNote(utcErrorS);
  }
  place.append(note);
}

/** A time that was shifted to the camera's own time zone, so it is read as UTC. */
function dateText(milliseconds) {
  const date = new Date(milliseconds);
  const hours = date.getUTCHours();
  const day = `${MONTHS[date.getUTCMonth()]}\u00a0${date.getUTCDate()},\u00a0${date.getUTCFullYear()}`;
  const time = `${hours % 12 || 12}:${twoDigits(date.getUTCMinutes())}:${twoDigits(date.getUTCSeconds())}`;
  return `${day} ${time}\u00a0${hours < 12 ? "AM" : "PM"}`;
}

function twoDigits(number) {
  return String(number).padStart(2, "0");
}

function isRight(errorS) {
  return Math.abs(errorS) <= RIGHT_WITHIN_S;
}

function clockClass(errorS) {
  return isRight(errorS) ? "right" : "off";
}

function clockNote(errorS) {
  if (isRight(errorS)) {
    return "Right, matches this phone";
  }
  const direction = errorS < 0 ? "behind" : "ahead of";
  return `${durationText(Math.abs(errorS))} ${direction} this phone`;
}

/** What to add when a wrong local time comes from the camera's time zone. */
function zoneHint(errorS, utcErrorS) {
  if (isRight(errorS)) {
    return "";
  }
  if (utcErrorS != null) {
    return isRight(utcErrorS) ? ": its time zone is off" : "";
  }
  const seconds = Math.abs(errorS);
  const pastHalfHour = seconds % HALF_HOUR_S;
  const isWholeHalfHours = pastHalfHour <= RIGHT_WITHIN_S || pastHalfHour >= HALF_HOUR_S - RIGHT_WITHIN_S;
  const isZoneSized = seconds >= HALF_HOUR_S - RIGHT_WITHIN_S && seconds <= MOST_ZONES_APART_S + RIGHT_WITHIN_S;
  return isZoneSized && isWholeHalfHours ? ": probably its time zone" : "";
}

function durationText(seconds) {
  const [unitS, unit] = TIME_UNITS.find(([length]) => seconds >= length);
  const count = Math.round(seconds / unitS);
  return `${count} ${unit}${count === 1 ? "" : "s"}`;
}
