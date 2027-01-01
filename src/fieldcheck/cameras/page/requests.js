// What every part of the page uses. The scripts are sent as one, in the order given in pages.py.

const video = byId("v");

function byId(id) {
  return document.getElementById(id);
}

function wait(milliseconds) {
  return new Promise((done) => setTimeout(done, milliseconds));
}

/** Give the Zero an order. */
function post(path, order = {}) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(order),
  });
}

/** The connection the video, or the messages that set it up, come in by. */
function openVideoSocket() {
  const socket = new WebSocket(`ws://${location.host}/ws`);
  socket.binaryType = "arraybuffer";
  return socket;
}
