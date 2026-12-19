import { describe, expect, it, vi } from "vitest";
import { z } from "zod";

import { ApiError, apiDelete, apiGet, apiPost, dispositionFilename } from "@/lib/api";
import { apiErrorResponse, jsonResponse, mockApi } from "@/test/render";

const schema = z.object({ value: z.number() });

function mockFetch(response: Response | Error) {
  const fn =
    response instanceof Error
      ? vi.fn().mockRejectedValue(response)
      : vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fn);
  return fn;
}

async function catchApiError(promise: Promise<unknown>): Promise<ApiError> {
  const error = await promise.catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  return error as ApiError;
}

describe("apiGet", () => {
  it("returns validated data", async () => {
    mockFetch(jsonResponse({ value: 1 }));
    await expect(apiGet("/x", schema)).resolves.toEqual({ value: 1 });
  });

  it("parses the API error format", async () => {
    mockFetch(
      jsonResponse(
        { error: { code: "already_exists", message: "It exists.", details: { field: "name" } } },
        409,
        { "X-Request-ID": "req-1" },
      ),
    );
    const error = await catchApiError(apiGet("/x", schema));
    expect(error.status).toBe(409);
    expect(error.code).toBe("already_exists");
    expect(error.message).toBe("It exists.");
    expect(error.details).toEqual({ field: "name" });
    expect(error.requestId).toBe("req-1");
  });

  it("handles an error response that isn't JSON", async () => {
    mockFetch(new Response("<html>Bad gateway</html>", { status: 502 }));
    const error = await catchApiError(apiGet("/x", schema));
    expect(error.status).toBe(502);
    expect(error.code).toBe("unexpected_error");
  });

  it("reports network failures", async () => {
    mockFetch(new TypeError("Failed to fetch"));
    const error = await catchApiError(apiGet("/x", schema));
    expect(error.code).toBe("network_error");
    expect(error.status).toBe(0);
  });

  it("rejects a response that doesn't match the schema", async () => {
    mockFetch(jsonResponse({ value: "not a number" }));
    const error = await catchApiError(apiGet("/x", schema));
    expect(error.code).toBe("invalid_response");
  });
});

describe("writes and CSRF", () => {
  it("fetches a CSRF token first, then echoes it in a header", async () => {
    const fetchMock = mockApi({
      "POST /x": () => jsonResponse({ value: 2 }),
    });
    await expect(apiPost("/x", schema, { a: 1 })).resolves.toEqual({ value: 2 });

    expect(fetchMock.mock.calls.map(([path, init]) => `${init?.method} ${path}`)).toEqual([
      "GET /api/v1/auth/csrf",
      "POST /x",
    ]);
    const init = fetchMock.mock.calls[1]![1]!;
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-from-server");
    expect(init.body).toBe(JSON.stringify({ a: 1 }));
    expect(init.credentials).toBe("same-origin");
  });

  it("refreshes a stale token once and retries", async () => {
    document.cookie = "cp_csrf=stale";
    let attempts = 0;
    const fetchMock = mockApi({
      "POST /x": (_body, init) => {
        attempts += 1;
        const token = (init.headers as Record<string, string>)["X-CSRF-Token"];
        return token === "csrf-from-server"
          ? jsonResponse({ value: 3 })
          : apiErrorResponse(403, "csrf_failed");
      },
    });
    await expect(apiPost("/x", schema)).resolves.toEqual({ value: 3 });
    expect(attempts).toBe(2);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("doesn't retry other 403s", async () => {
    document.cookie = "cp_csrf=fine";
    mockApi({ "POST /x": () => apiErrorResponse(403, "forbidden") });
    const error = await catchApiError(apiPost("/x", schema));
    expect(error.code).toBe("forbidden");
  });

  it("returns nothing for a 204", async () => {
    document.cookie = "cp_csrf=fine";
    mockApi({ "DELETE /x": () => new Response(null, { status: 204 }) });
    await expect(apiDelete("/x")).resolves.toBeUndefined();
  });
});

describe("dispositionFilename", () => {
  it("prefers the UTF-8 form and falls back to the plain one", () => {
    expect(dispositionFilename("attachment; filename*=UTF-8''Ada%20CV%20%C3%A9.pdf")).toBe(
      "Ada CV é.pdf",
    );
    expect(dispositionFilename('attachment; filename="export.json"')).toBe("export.json");
    expect(dispositionFilename("attachment")).toBeNull();
  });
});
