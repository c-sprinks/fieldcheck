// The camera's login form.

let formCameraId = null; // the camera the form was filled in for
let makerDefault = null; // [user, password], when the maker has one
let isLoggingIn = false;

function showLoginForm(status) {
  const isShown = status.stage === "login";
  makerDefault = status.default;
  byId("form").hidden = !isShown;
  byId("def").hidden = !makerDefault;
  byId("clearrow").hidden = !status.clear_text_only;
  byId("allrow").hidden = status.cams.length < 2;
  byId("no").textContent = isShown ? status.msg : "";
  if (isShown) {
    if (!byId("u").value || formCameraId !== status.id) {
      byId("u").value = status.user;
      byId("p").value = "";
      byId("clear").checked = false;
    }
    formCameraId = status.id;
  }
  forgetTypedLogin(status.stage);
}

function forgetTypedLogin(stage) {
  const isCableEmpty = stage === "nothing" || stage === "looking";
  if (isCableEmpty) {
    byId("u").value = "";
  }
  if (isCableEmpty || stage === "live") {
    byId("p").value = "";
  }
}

function fillInMakerDefault() {
  const [user, password] = makerDefault;
  byId("u").value = user;
  byId("p").value = password;
}

function showOrHidePassword(event) {
  byId("p").type = event.target.checked ? "text" : "password";
}

/** Is this box ticked, and was it on the screen? */
function isTicked(boxId, rowId) {
  return !byId(rowId).hidden && byId(boxId).checked;
}

async function sendLogin(event) {
  event.preventDefault();
  if (isLoggingIn) {
    return;
  }
  isLoggingIn = true;
  byId("go").disabled = true;
  byId("go").textContent = "Checking...";
  byId("no").textContent = "";
  showNextStatusAgain();
  try {
    await post("/login", {
      id: formCameraId,
      user: byId("u").value,
      password: byId("p").value,
      all: isTicked("all", "allrow"),
      clear: isTicked("clear", "clearrow"),
    });
  } catch {
    // refresh() below shows that the Zero can't be reached.
  }
  isLoggingIn = false;
  byId("go").disabled = false;
  byId("go").textContent = "Open camera";
  await refresh();
}
