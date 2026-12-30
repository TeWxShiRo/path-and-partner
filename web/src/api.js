function apiPath(path) {
  if (path.startsWith("/api/") || path === "/api") return path;
  return `/api${path}`;
}

async function readBody(response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("The server returned an unreadable response. Please try again.");
  }
}

function errorMessage(data, response) {
  const detail = data?.detail || data?.error || response.statusText || "Request failed";
  if (detail === "sign_in_required") return "Please sign in again, then retry.";
  return typeof detail === "string" ? detail : JSON.stringify(detail);
}

function readCookie(name) {
  const parts = document.cookie.split(";").map((part) => part.trim());
  const match = parts.find((part) => part.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : "";
}

async function ensureCsrf() {
  if (readCookie("pp_csrf")) return readCookie("pp_csrf");
  const response = await fetch("/api/auth/csrf", { credentials: "include" });
  const data = await readBody(response);
  return data?.csrf_token || readCookie("pp_csrf");
}

async function refreshSession() {
  const csrf = await ensureCsrf();
  const response = await fetch("/api/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify({}),
    credentials: "include",
  });
  return response.ok;
}

export async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  let payload;
  if (form) {
    payload = form;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (method !== "GET") headers["X-CSRF-Token"] = await ensureCsrf();
  let response = await fetch(apiPath(path), { method, headers, body: payload, credentials: "include" });
  if (response.status === 401 && await refreshSession()) {
    if (method !== "GET") headers["X-CSRF-Token"] = readCookie("pp_csrf");
    response = await fetch(apiPath(path), { method, headers, body: payload, credentials: "include" });
  }
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  return data;
}

export async function login(email, password) {
  const form = new URLSearchParams();
  form.set("username", email);
  form.set("password", password);
  const response = await fetch("/api/auth/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": await ensureCsrf() },
    body: form,
    credentials: "include",
  });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  return data;
}

export async function verifyTwoFactor(challengeToken, code, rememberDevice) {
  const response = await fetch("/api/auth/2fa/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": await ensureCsrf() },
    body: JSON.stringify({ challenge_token: challengeToken, code, remember_device: rememberDevice }),
    credentials: "include",
  });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  return data;
}

export async function logout() {
  await fetch("/api/auth/logout", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": await ensureCsrf() },
    body: JSON.stringify({}),
    credentials: "include",
  }).catch(() => {});
}

export async function exploreDemo() {
  const response = await fetch("/api/auth/demo", {
    method: "POST",
    headers: { "X-CSRF-Token": await ensureCsrf() },
    credentials: "include",
  });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  return data;
}
