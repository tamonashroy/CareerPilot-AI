import { z } from "zod";

const errorEnvelopeSchema = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    details: z.unknown().optional(),
  }),
});

/** Every failure from the API client, whether from the server, the network or a bad response. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: unknown = null,
    requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

export const CSRF_COOKIE = "cp_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
const CSRF_PATH = "/api/v1/auth/csrf";

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

function readCookie(name: string): string | null {
  for (const part of document.cookie.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return null;
}

async function send(method: Method, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const isForm = body instanceof FormData;
  // The browser sets a multipart Content-Type, with its boundary, for FormData.
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (method !== "GET") {
    const token = readCookie(CSRF_COOKIE);
    if (token) headers[CSRF_HEADER] = token;
  }
  try {
    return await fetch(path, {
      method,
      credentials: "same-origin",
      headers,
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "Could not reach the server.");
  }
}

async function toError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID");
  const parsed = errorEnvelopeSchema.safeParse(await readJson(response));
  if (parsed.success) {
    const { code, message, details } = parsed.data.error;
    return new ApiError(response.status, code, message, details ?? null, requestId);
  }
  return new ApiError(
    response.status,
    "unexpected_error",
    "The server returned an unexpected error.",
    null,
    requestId,
  );
}

/** Makes sure this browser has a CSRF cookie, which every change to data must echo. */
export async function ensureCsrfToken(force = false): Promise<void> {
  if (!force && readCookie(CSRF_COOKIE)) return;
  const response = await send("GET", CSRF_PATH);
  if (!response.ok) throw await toError(response);
}

async function request<T>(
  method: Method,
  path: string,
  schema: z.ZodType<T> | null,
  body?: unknown,
): Promise<T> {
  if (method !== "GET") await ensureCsrfToken();
  let response = await send(method, path, body);

  // A token from before a sign-in or sign-out no longer matches: get a fresh one and retry once.
  if (method !== "GET" && response.status === 403) {
    const error = await toError(response.clone());
    if (error.code === "csrf_failed") {
      await ensureCsrfToken(true);
      response = await send(method, path, body);
    }
  }

  if (!response.ok) throw await toError(response);
  if (schema === null) return undefined as T;

  const requestId = response.headers.get("X-Request-ID");
  const parsed = schema.safeParse(await readJson(response));
  if (!parsed.success) {
    throw new ApiError(
      response.status,
      "invalid_response",
      "The server returned an unexpected response.",
      null,
      requestId,
    );
  }
  return parsed.data;
}

export const apiGet = <T>(path: string, schema: z.ZodType<T>) => request("GET", path, schema);

export const apiPost = <T>(path: string, schema: z.ZodType<T> | null, body?: unknown) =>
  request("POST", path, schema, body);

export const apiPut = <T>(path: string, schema: z.ZodType<T>, body?: unknown) =>
  request("PUT", path, schema, body);

export const apiPatch = <T>(path: string, schema: z.ZodType<T>, body?: unknown) =>
  request("PATCH", path, schema, body);

export const apiDelete = (path: string, body?: unknown) =>
  request<void>("DELETE", path, null, body);

/** Uploads one file as multipart form data, in the field the endpoint expects. */
export const apiUpload = <T>(path: string, schema: z.ZodType<T>, file: File, field = "file") => {
  const form = new FormData();
  form.append(field, file);
  return request("POST", path, schema, form);
};

/** The filename from a Content-Disposition header, preferring the UTF-8 `filename*` form. */
export function dispositionFilename(disposition: string): string | null {
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  if (encoded) {
    try {
      return decodeURIComponent(encoded);
    } catch {
      // fall through to the plain form
    }
  }
  return /filename="([^"]+)"/.exec(disposition)?.[1] ?? null;
}

/** Downloads a GET response as a file, using the filename the server suggests. */
export async function apiDownload(path: string, fallbackName: string): Promise<void> {
  const response = await send("GET", path);
  if (!response.ok) throw await toError(response);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = dispositionFilename(disposition) ?? fallbackName;
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

const healthSchema = z.object({ status: z.literal("ok") });
const readySchema = z.object({
  status: z.literal("ready"),
  database: z.literal("ok"),
  migrations: z.literal("ok"),
});

export const readyErrorDetailsSchema = z.object({
  database: z.string(),
  migrations: z.string(),
});

export const getHealth = () => apiGet("/health", healthSchema);
export const getReady = () => apiGet("/ready", readySchema);
