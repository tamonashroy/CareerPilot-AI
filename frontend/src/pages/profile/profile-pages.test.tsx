import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { precheck } from "@/pages/profile/import-page";
import { apiErrorResponse, jsonResponse, ME, mockApi, renderRoute } from "@/test/render";

const signedIn = { "GET /api/v1/auth/me": () => jsonResponse(ME) };
const NOW = "2026-12-10T09:00:00Z";

function fact(overrides: Record<string, unknown> = {}) {
  return {
    id: "f1",
    section: "skill",
    data: { name: "Python", proficiency: null, last_used: null },
    source: "manual",
    status: "confirmed",
    source_text: null,
    cv_document_id: null,
    linked_fact_ids: [],
    created_at: NOW,
    updated_at: NOW,
    confirmed_at: NOW,
    ...overrides,
  };
}

const experience = fact({
  id: "e1",
  section: "experience",
  data: {
    title: "Data Engineer",
    employer: "Analytical Engines",
    location: null,
    start_date: "2019-03",
    end_date: null,
    is_current: true,
    description: null,
    highlights: ["Built pipelines"],
  },
});

function profileResponse(facts: unknown[], pending = 0, version = 2) {
  return jsonResponse({
    version: facts.length
      ? { version_number: version, change_summary: "Added a skill", created_at: NOW }
      : null,
    facts,
    pending_review: pending,
  });
}

function doc(run: Record<string, unknown> | null) {
  return {
    id: "d1",
    original_filename: "Ada CV.pdf",
    file_type: "pdf",
    size_bytes: 52000,
    char_count: 1200,
    created_at: NOW,
    latest_run: run && {
      id: "r1",
      status: "succeeded",
      facts_created: 4,
      facts_dropped: 0,
      error_code: null,
      error_message: null,
      created_at: NOW,
      finished_at: NOW,
      ...run,
    },
  };
}

const page = (items: unknown[]) => ({ items, total: items.length, offset: 0, limit: 50 });

describe("ProfilePage", () => {
  it("shows confirmed facts by section, the version and pending reviews", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile": () => profileResponse([experience, fact()], 3),
    });
    renderRoute("/profile");
    expect(await screen.findByText("Data Engineer at Analytical Engines")).toBeInTheDocument();
    expect(screen.getByText("Mar 2019 – Present")).toBeInTheDocument();
    expect(screen.getByText("Built pipelines")).toBeInTheDocument();
    expect(screen.getByText("Python")).toBeInTheDocument();
    expect(screen.getByText(/Version 2/)).toBeInTheDocument();
    expect(screen.getByText(/3 facts from your CV are waiting/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review them" })).toHaveAttribute(
      "href",
      "/profile/review",
    );
  });

  it("shows a start message when the profile is empty", async () => {
    mockApi({ ...signedIn, "GET /api/v1/profile": () => profileResponse([]) });
    renderRoute("/profile");
    expect(await screen.findByRole("heading", { name: "Start your profile" })).toBeVisible();
    expect(screen.getByText("No confirmed facts yet.")).toBeInTheDocument();
  });

  it("shows an error with a retry", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile": () => apiErrorResponse(500, "internal_error", "Broken."),
    });
    renderRoute("/profile");
    expect(await screen.findByRole("alert")).toHaveTextContent("Broken.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("adds a skill by hand, sending empty fields as null", async () => {
    let facts: unknown[] = [];
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile": () => profileResponse(facts),
      "POST /api/v1/profile/facts": (body) => {
        facts = [fact({ data: (body as { data: unknown }).data })];
        return jsonResponse(facts[0], 201);
      },
    });
    renderRoute("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Add skill" }));
    await userEvent.type(screen.getByLabelText("Skill (required)"), "Go");
    await userEvent.selectOptions(screen.getByLabelText("Proficiency"), "advanced");
    await userEvent.click(screen.getByRole("button", { name: "Add skill" }));

    expect(await screen.findByText("Go")).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([path]) => path === "/api/v1/profile/facts");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      section: "skill",
      data: { name: "Go", proficiency: "advanced", last_used: null },
    });
  });

  it("checks dates before sending and shows the server's field errors", async () => {
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile": () => profileResponse([]),
      "POST /api/v1/profile/facts": () =>
        jsonResponse(
          {
            error: {
              code: "validation_error",
              message: "Invalid request.",
              details: [{ field: "data.name", message: "Too long.", type: "x" }],
            },
          },
          422,
        ),
    });
    renderRoute("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Add skill" }));
    await userEvent.type(screen.getByLabelText("Skill (required)"), "Go");
    await userEvent.type(screen.getByLabelText("Last used"), "June 2024");
    await userEvent.click(screen.getByRole("button", { name: "Add skill" }));
    expect(await screen.findByText("Use YYYY or YYYY-MM, e.g. 2021-03")).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([p, i]) => p === "/api/v1/profile/facts" && i?.method === "POST"),
    ).toBe(false);

    await userEvent.clear(screen.getByLabelText("Last used"));
    await userEvent.click(screen.getByRole("button", { name: "Add skill" }));
    expect(await screen.findByText("Too long.")).toBeInTheDocument();
  });

  it("links a skill to the experience that supports it", async () => {
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile": () => profileResponse([experience, fact()]),
      "PUT /api/v1/profile/facts/f1/links": () => jsonResponse(fact({ linked_fact_ids: ["e1"] })),
    });
    renderRoute("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Link evidence for Python" }));
    const group = screen.getByRole("group", { name: "Where did you use Python?" });
    await userEvent.click(within(group).getByRole("checkbox", { name: /Data Engineer/ }));
    await userEvent.click(screen.getByRole("button", { name: "Save evidence" }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([p]) => p === "/api/v1/profile/facts/f1/links");
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ supporting_fact_ids: ["e1"] });
    });
  });
});

describe("ImportPage", () => {
  it("rejects files the server wouldn't accept, before uploading", () => {
    expect(precheck(new File(["x"], "cv.txt"))).toMatch(/PDF or a .docx/);
    expect(precheck(new File([], "cv.pdf"))).toBe("The file is empty.");
    const big = new File(["x"], "cv.pdf");
    Object.defineProperty(big, "size", { value: 11 * 1024 * 1024 });
    expect(precheck(big)).toBe("The file is larger than 10 MB.");
    expect(precheck(new File(["%PDF-"], "CV.PDF"))).toBeNull();
  });

  it("uploads a CV and lists it while it's being read", async () => {
    let docs: unknown[] = [];
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile/cv?limit=50": () => jsonResponse(page(docs)),
      "POST /api/v1/profile/cv": () => {
        docs = [doc({ status: "queued", facts_created: null, finished_at: null })];
        return jsonResponse(docs[0], 202);
      },
    });
    renderRoute("/profile/import");
    expect(await screen.findByText("You haven't uploaded a CV yet.")).toBeInTheDocument();

    const input = screen.getByLabelText("Choose a file");
    await userEvent.upload(
      input,
      new File(["%PDF-1.4"], "Ada CV.pdf", { type: "application/pdf" }),
    );

    expect(await screen.findByText(/We're reading it now/)).toBeInTheDocument();
    expect(await screen.findByText("Waiting to start…")).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([p]) => p === "/api/v1/profile/cv");
    expect(call?.[1]?.body).toBeInstanceOf(FormData);
  });

  it("explains failures and offers a retry", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile/cv?limit=50": () =>
        jsonResponse(
          page([
            doc({
              status: "failed",
              error_code: "password_protected",
              error_message: "This PDF is password-protected.",
            }),
          ]),
        ),
    });
    renderRoute("/profile/import");
    expect(await screen.findByText("This PDF is password-protected.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("links a finished upload to its review", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile/cv?limit=50": () => jsonResponse(page([doc({ facts_dropped: 1 })])),
    });
    renderRoute("/profile/import");
    expect(await screen.findByText(/Found 4 facts/)).toHaveTextContent(
      "Left out 1 the AI couldn't match",
    );
    expect(screen.getByRole("link", { name: "Review them" })).toHaveAttribute(
      "href",
      "/profile/review",
    );
  });
});

describe("ReviewPage", () => {
  const pending = fact({
    id: "p1",
    status: "extracted",
    source: "cv",
    confirmed_at: null,
    source_text: "Skills: Python, PostgreSQL",
  });

  it("shows each fact with its source and confirms it", async () => {
    let items: unknown[] = [pending];
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile/facts?status=extracted&limit=200": () => jsonResponse(page(items)),
      "POST /api/v1/profile/facts/confirm": () => {
        items = [];
        return jsonResponse(page([{ ...pending, status: "confirmed", confirmed_at: NOW }]));
      },
    });
    renderRoute("/profile/review");
    expect(await screen.findByText("Skills: Python, PostgreSQL")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm Python" }));
    expect(await screen.findByRole("heading", { name: "Nothing to review" })).toBeVisible();
    const call = fetchMock.mock.calls.find(([p]) => p === "/api/v1/profile/facts/confirm");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ ids: ["p1"] });
  });

  it("discards a fact", async () => {
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile/facts?status=extracted&limit=200": () => jsonResponse(page([pending])),
      "DELETE /api/v1/profile/facts/p1": () => new Response(null, { status: 204 }),
    });
    renderRoute("/profile/review");
    await userEvent.click(await screen.findByRole("button", { name: "Discard Python" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([p, i]) => p === "/api/v1/profile/facts/p1" && i?.method === "DELETE",
        ),
      ).toBe(true),
    );
  });

  it("confirms a whole section at once", async () => {
    const second = { ...pending, id: "p2", data: { name: "SQL" } };
    const fetchMock = mockApi({
      ...signedIn,
      "GET /api/v1/profile/facts?status=extracted&limit=200": () =>
        jsonResponse(page([pending, second])),
      "POST /api/v1/profile/facts/confirm": () => jsonResponse(page([])),
    });
    renderRoute("/profile/review");
    await userEvent.click(await screen.findByRole("button", { name: "Confirm all 2" }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([p]) => p === "/api/v1/profile/facts/confirm");
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ ids: ["p1", "p2"] });
    });
  });
});

describe("HistoryPage", () => {
  it("lists versions and shows a snapshot", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile/versions?limit=200": () =>
        jsonResponse(
          page([{ version_number: 1, change_summary: "Added a skill", created_at: NOW }]),
        ),
      "GET /api/v1/profile/versions/1": () =>
        jsonResponse({
          version_number: 1,
          change_summary: "Added a skill",
          created_at: NOW,
          snapshot: {
            facts: [
              {
                id: "f1",
                section: "skill",
                source: "manual",
                data: { name: "Go" },
                confirmed_at: NOW,
              },
            ],
            links: [],
          },
        }),
    });
    renderRoute("/profile/history");
    expect(await screen.findByText("Version 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "View" }));
    const skills = await screen.findByRole("region", { name: "Skills" });
    expect(within(skills).getByText("Go")).toBeInTheDocument();
  });

  it("explains an empty history", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/profile/versions?limit=200": () => jsonResponse(page([])),
    });
    renderRoute("/profile/history");
    expect(await screen.findByText(/No versions yet/)).toBeInTheDocument();
  });
});

vi.stubGlobal("confirm", () => true);
