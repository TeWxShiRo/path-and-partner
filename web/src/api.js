const TOKEN_KEY = "pp_token";
const REFRESH_KEY = "pp_refresh";

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

function setRefresh(token) {
  if (token) localStorage.setItem(REFRESH_KEY, token);
  else localStorage.removeItem(REFRESH_KEY);
}

async function refreshSession() {
  const refresh = localStorage.getItem(REFRESH_KEY);
  if (!refresh) return false;
  const response = await fetch("/api/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refresh }),
    credentials: "include",
  });
  const data = await readBody(response);
  if (!response.ok) {
    setToken(null);
    setRefresh(null);
    return false;
  }
  setToken(data.access_token);
  setRefresh(data.refresh_token);
  return true;
}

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

export async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) {
    payload = form;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let response = await fetch(apiPath(path), { method, headers, body: payload, credentials: "include" });
  if (response.status === 401 && await refreshSession()) {
    const retryHeaders = { ...headers, Authorization: `Bearer ${getToken()}` };
    response = await fetch(apiPath(path), { method, headers: retryHeaders, body: payload, credentials: "include" });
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
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form,
    credentials: "include",
  });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  setToken(data.access_token);
  setRefresh(data.refresh_token);
  return data;
}

export async function logout() {
  const refresh = localStorage.getItem(REFRESH_KEY);
  if (refresh) {
    await fetch("/api/auth/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
      credentials: "include",
    }).catch(() => {});
  }
  setToken(null);
  setRefresh(null);
}

export async function exploreDemo() {
  const response = await fetch("/api/auth/demo", { method: "POST", credentials: "include" });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  setToken(data.access_token);
  setRefresh(data.refresh_token);
  return data;
}
