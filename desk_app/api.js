// The only place the app talks to the server. Same origin, the browser's
// cached dashboard login; a failed call throws an Error whose message is the
// sentence the server sent, ready to show as it is.

async function request(method, path, body) {
  const init = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(path, init);
  } catch (cause) {
    const err = new Error("Lost contact with the server.");
    err.offline = true;
    throw err;
  }
  let data = null;
  try {
    data = await resp.json();
  } catch (cause) {
    data = null;
  }
  if (!resp.ok) {
    let message = `The server answered ${resp.status}.`;
    if (data && typeof data.detail === "string" && data.detail) message = data.detail;
    else if (resp.status === 401) message = "Signed out. Reload the page to sign in again.";
    else if (resp.status === 422) message = "That was not accepted. Check what you typed.";
    const err = new Error(message);
    err.status = resp.status;
    throw err;
  }
  return data;
}

export function get(path) {
  return request("GET", path);
}

export function post(path, body) {
  return request("POST", path, body === undefined ? {} : body);
}
