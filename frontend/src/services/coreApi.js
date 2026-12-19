import { requestFailure, serverError } from './serverError.js';
import { invalidateReads, suppressOwnReads } from './realtime.js';

const readersCache = new Map();
const READERS_CACHE_TTL_MS = 15000;

async function parseFrappeResponse(response, write) {
  const body = await response.json().catch(() => null);
  if (
    !response.ok ||
    !body ||
    body.exc ||
    body.exception ||
    !("message" in body)
  ) {
    const message = response.status === 401 ? requestFailure(401) : serverError(body, requestFailure(response.status, write));
    throw Object.assign(Error(message), {
      status: response.status,
      exceptionType: typeof body?.exc_type === 'string' ? body.exc_type : '',
    });
  }
  return body.message;
}

export async function frappeRequest(
  method,
  values = {},
  write = false,
  options = {},
) {
  const query = new URLSearchParams(
    Object.entries(values).filter(([, value]) => value != null),
  );
  let response;
  try {
    response = await fetch(
      "/api/method/" + method + (write || !query.size ? "" : "?" + query),
      {
        method: write ? "POST" : "GET",
        credentials: "same-origin",
        signal: options.signal,
        keepalive: Boolean(options.keepalive),
        headers: {
          Accept: "application/json",
          ...(write
            ? {
                "Content-Type": "application/json",
                "X-Frappe-CSRF-Token":
                  window.frappe?.csrf_token || window.csrf_token || "",
              }
            : {}),
        },
        ...(write ? { body: JSON.stringify(values) } : {}),
      },
    );
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw Error(
      "Connection lost. Check the connection and try again.",
    );
  }
  return parseFrappeResponse(response, write);
}

export async function postForm(method, formData, options = {}) {
  const fullMethod = method.startsWith("relay_core.") ? method : "relay_core." + method;
  let response;
  try {
    response = await fetch("/api/method/" + fullMethod, {
      method: "POST",
      credentials: "same-origin",
      signal: options.signal,
      keepalive: Boolean(options.keepalive),
      headers: {
        Accept: "application/json",
        "X-Frappe-CSRF-Token":
          window.frappe?.csrf_token || window.csrf_token || "",
      },
      body: formData,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw Error(
      "Connection lost. Check the connection and try again.",
    );
  }
  return parseFrappeResponse(response, true);
}

export function seedReaders(names, readers) {
  if (!Array.isArray(names) || !names.length || readers == null) return;
  if (readersCache.size > 20) readersCache.clear();
  const result = Array.isArray(readers) ? { readers, more: false } : readers;
  readersCache.set(JSON.stringify(names), {
    result,
    expiresAt: Date.now() + READERS_CACHE_TTL_MS,
  });
}

export function clearReadersCache() {
  readersCache.clear();
}

export async function coreApi(method, values = {}, write = false, options = {}) {
  if (!write && method === 'message_reads.cursors' && typeof values.messages === 'string') {
    const entry = readersCache.get(values.messages);
    if (entry) {
      readersCache.delete(values.messages);
      if (entry.expiresAt > Date.now()) return entry.result;
    }
  }
  const isReadWrite = write && (
    ['message_reads.mark', 'message_reads.mark_chat', 'business_inbox.mark_visible'].includes(method) ||
    (['inbox.update', 'business_inbox.read'].includes(method) && values.last_read)
  );
  const isViewWrite = write && ['business_inbox.save_view', 'inbox.save_view'].includes(method);
  if (isReadWrite) readersCache.clear();
  if (isReadWrite || isViewWrite) suppressOwnReads(2500);
  const result = await frappeRequest("relay_core." + method, values, write, options);
  if (isReadWrite) invalidateReads({ method, values, result });
  else if (isViewWrite) suppressOwnReads(2500);
  return result;
}
coreApi.postForm = postForm;
coreApi.seedReaders = seedReaders;
