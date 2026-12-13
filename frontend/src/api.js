import { clearSession, endSession, getToken, SESSION_ENDED } from "./auth.js";

const configuredApiUrl = import.meta.env.VITE_API_URL || (import.meta.env.DEV ? "http://127.0.0.1:8000" : "");
export const API_URL = configuredApiUrl.replace(/\/+$/, "");

export const MESSAGES = {
  dailyLimit: "Daily limit reached. The planner has used today's allowance; please try again tomorrow.",
  dropped: "The connection dropped before the plan finished. Please retry.",
  unreachable: `Could not reach the planner at ${API_URL}. Check that the backend is running, then retry.`,
  badResponse: "The planner sent a response that could not be read. Please retry.",
  optionsFailed: "Trip options could not be loaded. Please retry.",
};

export const ERROR_MESSAGES = {
  destination_unavailable: "That destination isn't available yet.",
  model_unavailable: "The planning model is temporarily unavailable. Please retry.",
  quota_reached: "Daily planning limit reached. Please try again tomorrow.",
  index_missing: "The travel guide index is not available. Please try again later.",
  plan_failed: "Planning failed. Please retry.",
};

const PLAN_EVENTS = new Set(["step", "result", "error"]);

function isAbort(error) {
  return error?.name === "AbortError";
}

function statusMessage(status, body) {
  if (status === 429) {
    if (typeof body?.detail === "string" && body.detail) return body.detail;
    return MESSAGES.dailyLimit;
  }
  if (status === 422 && Array.isArray(body?.detail)) {
    const details = body.detail.map((item) => item?.msg).filter(Boolean);
    if (details.length) return `Some trip details were not accepted: ${details.join("; ")}.`;
  }
  if (typeof body?.detail === "string" && body.detail) return body.detail;
  return `The planner is unavailable right now (HTTP ${status}). Please retry.`;
}

async function readJson(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function validOptions(data) {
  return (
    data &&
    Array.isArray(data.destinations) &&
    data.destinations.every((item) => typeof item?.name === "string" && item.name) &&
    Array.isArray(data.styles) &&
    Array.isArray(data.interest_suggestions) &&
    Number.isInteger(data.day_range?.min) &&
    Number.isInteger(data.day_range?.max)
  );
}

export async function fetchOptions({ signal } = {}) {
  try {
    const response = await fetch(`${API_URL}/options`, { signal });
    const data = await readJson(response);
    if (response.status === 401) {
      endSession();
      return { ok: false, status: 401, message: SESSION_ENDED };
    }
    if (!response.ok) return { ok: false, message: statusMessage(response.status, data) };
    if (!validOptions(data)) return { ok: false, message: MESSAGES.optionsFailed };
    return { ok: true, options: data };
  } catch (error) {
    if (isAbort(error)) return { ok: false, aborted: true, message: "" };
    return { ok: false, message: MESSAGES.unreachable };
  }
}

function parseBlock(block) {
  let event = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  return data.length ? { event, data: data.join("\n") } : null;
}

export function createEventParser() {
  let buffer = "";
  let pendingCR = false;
  return {
    push(chunk) {
      if (pendingCR && chunk.startsWith("\n")) chunk = chunk.slice(1);
      pendingCR = chunk.endsWith("\r");
      buffer += chunk.replace(/\r\n?/g, "\n");
      const events = [];
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const parsed = parseBlock(buffer.slice(0, boundary));
        if (parsed) events.push(parsed);
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
      }
      return events;
    },
  };
}

function safeDeliver(onEvent, event) {
  try {
    onEvent(event);
  } catch (error) {
    console.error("Plan event handler failed", error);
  }
}

export async function streamPlan(request, onEvent, { signal } = {}) {
  const fail = (errorInfo) => {
    const errorData = typeof errorInfo === "string" ? { message: errorInfo } : errorInfo;
    safeDeliver(onEvent, { type: "error", data: errorData });
    return { ok: false, message: errorData.message };
  };

  let response;
  const token = getToken();
  try {
    response = await fetch(`${API_URL}/plan`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify(request),
      signal,
    });
  } catch (error) {
    if (isAbort(error)) return { ok: false, aborted: true };
    return fail(MESSAGES.unreachable);
  }

  if (response.status === 401) {
    endSession();
    return fail(SESSION_ENDED);
  }
  if (!response.ok) {
    const data = await readJson(response);
    if (response.status === 429) {
      return fail({
        code: "quota_reached",
        message: statusMessage(response.status, data),
        retryable: false,
      });
    }
    return fail(statusMessage(response.status, data));
  }
  if (!response.body) return fail(MESSAGES.badResponse);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = createEventParser();
  let finished = false;
  let gotResult = false;

  const handle = (raw) => {
    if (!PLAN_EVENTS.has(raw.event)) return;
    let data;
    try {
      data = JSON.parse(raw.data);
    } catch {
      finished = true;
      fail(MESSAGES.badResponse);
      return;
    }
    if (raw.event === "error") {
      finished = true;
      const message = typeof data?.message === "string" && data.message ? data.message : MESSAGES.dropped;
      safeDeliver(onEvent, { type: "error", data: { ...data, message } });
      return;
    }
    if (raw.event === "result") {
      finished = true;
      gotResult = true;
    }
    safeDeliver(onEvent, { type: raw.event, data });
  };

  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) {
        for (const raw of parser.push(decoder.decode())) if (!finished) handle(raw);
        break;
      }
      for (const raw of parser.push(decoder.decode(value, { stream: true }))) {
        if (finished) break;
        handle(raw);
      }
    }
  } catch (error) {
    if (isAbort(error)) return { ok: false, aborted: true };
    if (!finished) return fail(MESSAGES.dropped);
  } finally {
    if (finished) reader.cancel().catch(() => {});
  }

  if (!finished) return fail(MESSAGES.dropped);
  return { ok: gotResult };
}

function apiRequest(path, { method = "GET", body, auth = false, signal } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = auth ? getToken() : null;
  if (token) headers.Authorization = `Bearer ${token}`;

  return fetch(`${API_URL}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal,
  }).then(async (response) => {
    if (response.status === 401) {
      const sessionEnded = endSession();
      return { ok: false, status: 401, sessionEnded, message: sessionEnded || auth ? SESSION_ENDED : "Incorrect email or password." };
    }
    const data = response.status === 204 ? null : await readJson(response);
    if (!response.ok) return { ok: false, status: response.status, data, message: statusMessage(response.status, data) };
    return { ok: true, status: response.status, data };
  }).catch((error) => {
    if (isAbort(error)) return { ok: false, aborted: true, message: "" };
    return { ok: false, message: MESSAGES.unreachable };
  });
}

export function registerAccount(email, password) {
  return apiRequest("/auth/register", { method: "POST", body: { email, password } });
}

export function loginAccount(email, password) {
  return apiRequest("/auth/login", { method: "POST", body: { email, password } });
}

export function logoutAccount() {
  const response = getToken() ? apiRequest("/auth/logout", { method: "POST", auth: true }) : Promise.resolve({ ok: true, status: 204, data: null });
  clearSession();
  return response;
}

export function fetchMe() {
  if (!getToken()) return Promise.resolve({ ok: false, message: "" });
  return apiRequest("/auth/me", { auth: true });
}

export function createTrip(request, result) {
  const { avoid: _avoid, ...tripRequest } = request || {};
  return apiRequest("/trips", {
    method: "POST",
    auth: true,
    body: {
      request: tripRequest,
      result: {
        draft: result?.draft,
        checks: result?.checks || [],
        cost_breakdown: result?.cost_breakdown || {},
        trace: result?.trace || [],
        demo: result?.demo === true,
      },
    },
  });
}

export function approveTrip(tripId) {
  return apiRequest(`/trips/${encodeURIComponent(tripId)}/approve`, { method: "POST", auth: true });
}

export function listTrips() {
  return apiRequest("/trips", { auth: true });
}

export function fetchTrip(tripId) {
  return apiRequest(`/trips/${encodeURIComponent(tripId)}`, { auth: true });
}

export function deleteTrip(tripId) {
  return apiRequest(`/trips/${encodeURIComponent(tripId)}`, { method: "DELETE", auth: true });
}

export function parseTripDescription(text) {
  return apiRequest("/parse-trip", { method: "POST", auth: true, body: { text } });
}

export function askGuide(destination, question) {
  return apiRequest("/ask", { method: "POST", auth: true, body: { destination, question } });
}
