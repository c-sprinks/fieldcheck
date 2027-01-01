// Runs once, when the page is opened.

/** Which video formats this browser plays, for the Zero's log: it tells who could watch H.265. */
function reportPlayers() {
  const MediaSourceKind = window.ManagedMediaSource || window.MediaSource;

  function playsOverWebRtc(format) {
    try {
      const { codecs } = RTCRtpReceiver.getCapabilities("video");
      return codecs.some((codec) => codec.mimeType.toLowerCase() === `video/${format}`);
    } catch {
      return false;
    }
  }

  function playsOverMse(kind) {
    return Boolean(MediaSourceKind) && MediaSourceKind.isTypeSupported(`video/mp4; codecs="${kind}"`);
  }

  post("/can", {
    h265_webrtc: playsOverWebRtc("h265"),
    h265_mse: playsOverMse("hvc1.1.6.L153.B0"),
    h264_webrtc: playsOverWebRtc("h264"),
    h264_mse: playsOverMse("avc1.640029"),
  }).catch(() => {});
}

byId("def").onclick = fillInMakerDefault;
byId("eye").onchange = showOrHidePassword;
byId("form").onsubmit = sendLogin;
byId("forget").onclick = () => post("/forget").then(refresh);
byId("back").onclick = () => post("/back").then(refresh);
byId("again").onclick = () => {
  byId("again").disabled = true;
  post("/again").then(refresh);
};

setInterval(reportPlayback, 15000);
setInterval(showClock, 1000);
for (let count = 0; count < STILLS_AT_ONCE; count++) {
  keepAskingStills();
}
keepRefreshing();
reportPlayers();
