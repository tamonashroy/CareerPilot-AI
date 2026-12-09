import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";

import { routes } from "@/app/routes";
import { ThemeProvider } from "@/components/theme/theme-provider";

/** Renders the real app routes at a given path, with retries off so failures show immediately. */
export function renderRoute(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>
    </ThemeProvider>,
  );
}

export function jsonResponse(body: unknown, status = 200, headers: HeadersInit = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

type Handler = (body: unknown, init: RequestInit) => Response | Promise<Response>;

/**
 * Stubs fetch with handlers keyed by "METHOD /path". An unexpected request fails the test, and
 * the session check answers "signed out" unless a handler says otherwise.
 */
export function mockApi(handlers: Record<string, Handler>) {
  const fn = vi.fn(async (path: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${path}`;
    const handler = handlers[key] ?? DEFAULT_HANDLERS[key];
    if (!handler) throw new Error(`Unexpected request: ${key}`);
    const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    return handler(body, init);
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

export function apiErrorResponse(status: number, code: string, message = "Error.") {
  return jsonResponse({ error: { code, message } }, status);
}

const DEFAULT_HANDLERS: Record<string, Handler> = {
  "GET /api/v1/auth/me": () => apiErrorResponse(401, "not_authenticated", "Please sign in."),
  "GET /api/v1/auth/providers": () => jsonResponse({ google: false }),
  "GET /api/v1/auth/csrf": () => {
    document.cookie = "cp_csrf=csrf-from-server";
    return jsonResponse({ csrf_token: "csrf-from-server" });
  },
};

export const ME = {
  id: "7b0c8f2e-0000-4000-8000-000000000001",
  email: "ada@example.com",
  role: "user",
  email_verified: true,
  has_password: true,
  google_linked: false,
  created_at: "2026-12-01T10:00:00Z",
};
