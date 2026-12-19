import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { apiErrorResponse, jsonResponse, ME, mockApi, renderRoute } from "@/test/render";

const signedIn = { "GET /api/v1/auth/me": () => jsonResponse(ME) };
const emptyProfile = {
  "GET /api/v1/profile": () => jsonResponse({ version: null, facts: [], pending_review: 0 }),
};

describe("routing by session", () => {
  it("sends a signed-out visitor from / to sign in", async () => {
    mockApi({});
    renderRoute("/");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("sends a signed-out visitor away from the account page", async () => {
    mockApi({});
    renderRoute("/account");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("sends a signed-in user from sign in to their profile", async () => {
    mockApi({ ...signedIn, ...emptyProfile });
    renderRoute("/login");
    expect(await screen.findByRole("heading", { name: "Your profile" })).toBeInTheDocument();
  });

  it("shows an error with a retry when the session can't be checked", async () => {
    mockApi({ "GET /api/v1/auth/me": () => apiErrorResponse(500, "internal_error", "Broken.") });
    renderRoute("/account");
    expect(await screen.findByRole("alert")).toHaveTextContent("Broken.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("LoginPage", () => {
  it("validates before sending anything", async () => {
    const fetchMock = mockApi({});
    renderRoute("/login");
    await userEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock.mock.calls.some(([path]) => path === "/api/v1/auth/login")).toBe(false);
  });

  it("shows the server's error", async () => {
    mockApi({
      "POST /api/v1/auth/login": () =>
        apiErrorResponse(401, "invalid_credentials", "The email or password is incorrect."),
    });
    renderRoute("/login");
    await userEvent.type(await screen.findByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "wrong password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The email or password is incorrect.",
    );
  });

  it("offers a new link when the email isn't confirmed", async () => {
    const fetchMock = mockApi({
      "POST /api/v1/auth/login": () => apiErrorResponse(403, "email_not_verified"),
      "POST /api/v1/auth/resend-verification": () =>
        jsonResponse({ status: "accepted", message: "We've sent a new link." }, 202),
    });
    renderRoute("/login");
    await userEvent.type(await screen.findByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "some password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await userEvent.click(
      await screen.findByRole("button", { name: "Send a new confirmation link" }),
    );
    expect(await screen.findByText("We've sent a new link.")).toBeInTheDocument();
    const resend = fetchMock.mock.calls.find(
      ([path]) => path === "/api/v1/auth/resend-verification",
    );
    expect(resend?.[1]?.body).toBe(JSON.stringify({ email: "ada@example.com" }));
  });

  it("signs in and goes to the profile page", async () => {
    let signedInNow = false;
    mockApi({
      "GET /api/v1/auth/me": () =>
        signedInNow ? jsonResponse(ME) : apiErrorResponse(401, "not_authenticated"),
      "POST /api/v1/auth/login": () => {
        signedInNow = true;
        return jsonResponse(ME);
      },
      ...emptyProfile,
    });
    renderRoute("/login");
    await userEvent.type(await screen.findByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "correct password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Your profile" })).toBeInTheDocument();
    expect(await screen.findByText("No confirmed facts yet.")).toBeInTheDocument();
  });

  it("shows Google only when it's set up, and reports a failed attempt", async () => {
    mockApi({ "GET /api/v1/auth/providers": () => jsonResponse({ google: true }) });
    renderRoute("/login?error=google");
    expect(await screen.findByRole("link", { name: "Continue with Google" })).toHaveAttribute(
      "href",
      "/api/v1/auth/google/start",
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Google sign-in didn't work.");
  });
});

describe("RegisterPage", () => {
  it("checks the password length and confirmation", async () => {
    mockApi({});
    renderRoute("/register");
    await userEvent.type(await screen.findByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "short");
    await userEvent.type(screen.getByLabelText("Confirm password"), "different");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Use at least 12 characters.")).toBeInTheDocument();
    expect(screen.getByText("The passwords don't match.")).toBeInTheDocument();
  });

  it("asks the user to check their email", async () => {
    mockApi({
      "POST /api/v1/auth/register": () =>
        jsonResponse({ status: "accepted", message: "Check your email for a link." }, 202),
    });
    renderRoute("/register");
    await userEvent.type(await screen.findByLabelText("Email"), "ada@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    await userEvent.type(screen.getByLabelText("Confirm password"), "a long enough password");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
  });
});

describe("email links", () => {
  it("confirms an email address from the link's token", async () => {
    const fetchMock = mockApi({
      "POST /api/v1/auth/verify-email": () => jsonResponse({ status: "ok" }),
    });
    renderRoute("/verify-email#token=abc123");
    expect(await screen.findByText(/Your email address is confirmed/)).toBeInTheDocument();
    const calls = fetchMock.mock.calls.filter(([path]) => path === "/api/v1/auth/verify-email");
    expect(calls).toHaveLength(1);
    expect(calls[0]![1]!.body).toBe(JSON.stringify({ token: "abc123" }));
  });

  it("explains an incomplete link", async () => {
    mockApi({});
    renderRoute("/verify-email");
    expect(await screen.findByRole("alert")).toHaveTextContent("This link is incomplete.");
  });

  it("explains an expired reset link", async () => {
    mockApi({
      "POST /api/v1/auth/reset-password": () =>
        apiErrorResponse(400, "invalid_token", "This link is invalid or has expired."),
    });
    renderRoute("/reset-password#token=old");
    await userEvent.type(await screen.findByLabelText("New password"), "a new long password");
    await userEvent.type(screen.getByLabelText("Confirm new password"), "a new long password");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("This link is invalid or has expired."),
    );
    expect(screen.getByRole("link", { name: "Ask for a new link" })).toBeInTheDocument();
  });
});

describe("AccountPage", () => {
  it("lists sessions and signs out another browser", async () => {
    let items = [
      {
        id: "s1",
        created_at: "2026-12-01T10:00:00Z",
        last_seen_at: "2026-12-09T10:00:00Z",
        user_agent: "Firefox on Linux",
        ip_address: "10.0.0.1",
        current: true,
      },
      {
        id: "s2",
        created_at: "2026-12-01T10:00:00Z",
        last_seen_at: "2026-12-08T10:00:00Z",
        user_agent: "Safari on iPhone",
        ip_address: null,
        current: false,
      },
    ];
    mockApi({
      ...signedIn,
      "GET /api/v1/account/sessions": () => jsonResponse({ items }),
      "DELETE /api/v1/account/sessions/s2": () => {
        items = items.filter((s) => s.id !== "s2");
        return new Response(null, { status: 204 });
      },
    });
    renderRoute("/account");
    expect(await screen.findByText("This browser · 10.0.0.1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign out Safari on iPhone" }));
    await waitFor(() => expect(screen.queryByText("Safari on iPhone")).not.toBeInTheDocument());
  });

  it("shows an error when sessions can't load", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/account/sessions": () => apiErrorResponse(500, "internal_error", "Broken."),
    });
    renderRoute("/account");
    expect(await screen.findByRole("alert")).toHaveTextContent("Broken.");
  });

  it("asks a Google-only user to type their email to delete the account", async () => {
    const fetchMock = mockApi({
      "GET /api/v1/auth/me": () =>
        jsonResponse({ ...ME, has_password: false, google_linked: true }),
      "GET /api/v1/account/sessions": () => jsonResponse({ items: [] }),
      "DELETE /api/v1/account": () => new Response(null, { status: 204 }),
    });
    renderRoute("/account");
    const field = await screen.findByLabelText("Type your email address to confirm");
    const button = screen.getByRole("button", { name: "Delete my account" });
    expect(button).toBeDisabled();
    await userEvent.type(field, "ada@example.com");
    await userEvent.click(button);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(
      ([path, init]) => path === "/api/v1/account" && init?.method === "DELETE",
    );
    expect(call?.[1]?.body).toBe(JSON.stringify({ confirm_email: "ada@example.com" }));
  });
});
