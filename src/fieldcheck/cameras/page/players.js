// The two ways to play the video: WebRTC first, MSE when that gives no picture.
// Each one starts playing and returns a function that ends it.

const PLAYERS = { webrtc: playWithWebRtc, mse: playWithMse };
const H264_KINDS = ["avc1.640029", "avc1.64002A", "avc1.640033"];
const MAX_BEHIND_S = 1.5;
const BEHIND_AFTER_JUMP_S = 0.2;
const MAX_KEPT_S = 40;
const KEPT_AFTER_CLEANUP_S = 15;

function startVideo() {
  video.play().catch(() => {});
}

function playWithWebRtc() {
  const connection = new RTCPeerConnection();
  const socket = openVideoSocket();

  function send(type, value) {
    socket.send(JSON.stringify({ type, value }));
  }

  connection.addTransceiver("video", { direction: "recvonly" });
  connection.ontrack = (event) => {
    video.srcObject = new MediaStream([event.track]);
    startVideo();
  };
  connection.onicecandidate = (event) => {
    if (event.candidate && socket.readyState === WebSocket.OPEN) {
      send("webrtc/candidate", event.candidate.candidate);
    }
  };

  socket.onopen = async () => {
    const offer = await connection.createOffer();
    await connection.setLocalDescription(offer);
    send("webrtc/offer", offer.sdp);
  };
  socket.onmessage = async (event) => {
    if (typeof event.data !== "string") {
      return;
    }
    const message = JSON.parse(event.data);
    if (message.type === "webrtc/answer") {
      await connection.setRemoteDescription({ type: "answer", sdp: message.value }).catch(() => {});
    } else if (message.type === "webrtc/candidate") {
      connection.addIceCandidate({ candidate: message.value, sdpMid: "0" }).catch(() => {});
    }
  };

  return () => {
    socket.close();
    connection.close();
    video.srcObject = null;
  };
}

function playWithMse() {
  const MediaSourceKind = window.ManagedMediaSource || MediaSource; // iPhones only have the managed one
  const source = new MediaSourceKind();
  const url = URL.createObjectURL(source);
  const pieces = [];
  let socket = null;
  let buffer = null;

  function appendNext() {
    if (!buffer || buffer.updating || !pieces.length) {
      return;
    }
    try {
      buffer.appendBuffer(pieces.shift());
    } catch {
      // Without new pieces the picture freezes, and then live.js starts the player again.
    }
  }

  /** Stay close to the newest picture, and drop old ones. Returns true while the buffer is busy dropping them. */
  function catchUp() {
    const ranges = video.buffered;
    if (!ranges.length) {
      return false;
    }
    const start = ranges.start(ranges.length - 1);
    const end = ranges.end(ranges.length - 1);
    if (video.currentTime < start) {
      video.currentTime = start;
    } else if (end - video.currentTime > MAX_BEHIND_S) {
      video.currentTime = end - BEHIND_AFTER_JUMP_S;
    }
    if (end - start > MAX_KEPT_S && !buffer.updating) {
      buffer.remove(0, end - KEPT_AFTER_CLEANUP_S);
      return true;
    }
    return false;
  }

  function openBuffer(kind) {
    buffer = source.addSourceBuffer(kind);
    buffer.mode = "segments";
    buffer.onupdateend = () => {
      if (!catchUp()) {
        appendNext();
      }
    };
  }

  function openSocket() {
    socket = openVideoSocket();
    socket.onopen = () => {
      const kinds = H264_KINDS.filter((kind) => MediaSourceKind.isTypeSupported(`video/mp4; codecs="${kind}"`));
      socket.send(JSON.stringify({ type: "mse", value: kinds.join() }));
    };
    socket.onmessage = (event) => {
      if (typeof event.data === "string") {
        const message = JSON.parse(event.data);
        if (message.type === "mse") {
          openBuffer(message.value);
          appendNext();
        }
      } else {
        pieces.push(event.data);
        appendNext();
      }
    };
    startVideo();
  }

  video.src = url;
  source.addEventListener("sourceopen", openSocket, { once: true });

  return () => {
    if (socket) {
      socket.close();
    }
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  };
}
