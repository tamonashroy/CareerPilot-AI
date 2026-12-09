import { z } from "zod";

import { apiDelete, apiDownload, apiGet, apiPatch, apiPost, apiPut, apiUpload } from "@/lib/api";

// --- Sections and their fields ------------------------------------------------------------------

export const SECTIONS = [
  "summary",
  "experience",
  "skill",
  "project",
  "education",
  "certification",
] as const;
export type Section = (typeof SECTIONS)[number];

export const SECTION_LABELS: Record<Section, { plural: string; singular: string }> = {
  summary: { plural: "Summary", singular: "summary" },
  experience: { plural: "Experience", singular: "role" },
  skill: { plural: "Skills", singular: "skill" },
  project: { plural: "Projects", singular: "project" },
  education: { plural: "Education", singular: "qualification" },
  certification: { plural: "Certifications", singular: "certification" },
};

/** Sections a skill can be linked to as evidence. */
export const SUPPORTING_SECTIONS: Section[] = [
  "experience",
  "project",
  "education",
  "certification",
];

export const PROFICIENCIES = ["beginner", "intermediate", "advanced", "expert"] as const;

export type FieldKind = "text" | "textarea" | "date" | "checkbox" | "list" | "proficiency";

export type FieldSpec = {
  name: string;
  label: string;
  kind: FieldKind;
  required?: boolean;
  hint?: string;
};

const DATE_HINT = "YYYY or YYYY-MM";

export const SECTION_FIELDS: Record<Section, FieldSpec[]> = {
  summary: [{ name: "text", label: "Summary", kind: "textarea", required: true }],
  experience: [
    { name: "title", label: "Job title", kind: "text", required: true },
    { name: "employer", label: "Employer", kind: "text", required: true },
    { name: "location", label: "Location", kind: "text" },
    { name: "start_date", label: "Start", kind: "date", hint: DATE_HINT },
    { name: "end_date", label: "End", kind: "date", hint: DATE_HINT },
    { name: "is_current", label: "I work here now", kind: "checkbox" },
    { name: "description", label: "Description", kind: "textarea" },
    { name: "highlights", label: "Highlights", kind: "list", hint: "One per line" },
  ],
  skill: [
    { name: "name", label: "Skill", kind: "text", required: true },
    { name: "proficiency", label: "Proficiency", kind: "proficiency" },
    { name: "last_used", label: "Last used", kind: "date", hint: DATE_HINT },
  ],
  project: [
    { name: "name", label: "Project", kind: "text", required: true },
    { name: "role", label: "Your role", kind: "text" },
    { name: "url", label: "Link", kind: "text" },
    { name: "start_date", label: "Start", kind: "date", hint: DATE_HINT },
    { name: "end_date", label: "End", kind: "date", hint: DATE_HINT },
    { name: "description", label: "Description", kind: "textarea" },
    { name: "technologies", label: "Technologies", kind: "list", hint: "One per line" },
  ],
  education: [
    { name: "institution", label: "Institution", kind: "text", required: true },
    { name: "qualification", label: "Qualification", kind: "text" },
    { name: "field_of_study", label: "Field of study", kind: "text" },
    { name: "start_date", label: "Start", kind: "date", hint: DATE_HINT },
    { name: "end_date", label: "End", kind: "date", hint: DATE_HINT },
    { name: "grade", label: "Grade", kind: "text" },
  ],
  certification: [
    { name: "name", label: "Certification", kind: "text", required: true },
    { name: "issuer", label: "Issuer", kind: "text" },
    { name: "issued_date", label: "Issued", kind: "date", hint: DATE_HINT },
    { name: "expiry_date", label: "Expires", kind: "date", hint: DATE_HINT },
    { name: "credential_id", label: "Credential ID", kind: "text" },
  ],
};

// --- API shapes ---------------------------------------------------------------------------------

const sectionSchema = z.enum(SECTIONS);
export const factSchema = z.object({
  id: z.string(),
  section: sectionSchema,
  data: z.record(z.string(), z.unknown()),
  source: z.enum(["cv", "manual", "voice"]),
  status: z.enum(["extracted", "confirmed"]),
  source_text: z.string().nullable(),
  cv_document_id: z.string().nullable(),
  linked_fact_ids: z.array(z.string()),
  created_at: z.string(),
  updated_at: z.string(),
  confirmed_at: z.string().nullable(),
});
export type Fact = z.infer<typeof factSchema>;
export type FactData = Record<string, unknown>;

const page = <T extends z.ZodType>(item: T) =>
  z.object({ items: z.array(item), total: z.number(), offset: z.number(), limit: z.number() });

const factListSchema = page(factSchema);

const runSchema = z.object({
  id: z.string(),
  status: z.enum(["queued", "running", "succeeded", "failed"]),
  facts_created: z.number().nullable(),
  facts_dropped: z.number().nullable(),
  error_code: z.string().nullable(),
  error_message: z.string().nullable(),
  created_at: z.string(),
  finished_at: z.string().nullable(),
});
export type ExtractionRun = z.infer<typeof runSchema>;

export const documentSchema = z.object({
  id: z.string(),
  original_filename: z.string(),
  file_type: z.enum(["pdf", "docx"]),
  size_bytes: z.number(),
  char_count: z.number().nullable(),
  created_at: z.string(),
  latest_run: runSchema.nullable(),
});
export type CvDocument = z.infer<typeof documentSchema>;
const documentListSchema = page(documentSchema);

const versionSummarySchema = z.object({
  version_number: z.number(),
  change_summary: z.string(),
  created_at: z.string(),
});
export type VersionSummary = z.infer<typeof versionSummarySchema>;
const versionListSchema = page(versionSummarySchema);

const snapshotFactSchema = z.object({
  id: z.string(),
  section: sectionSchema,
  source: z.string(),
  data: z.record(z.string(), z.unknown()),
  confirmed_at: z.string().nullable(),
});
export type SnapshotFact = z.infer<typeof snapshotFactSchema>;
const versionSchema = versionSummarySchema.extend({
  snapshot: z.object({
    facts: z.array(snapshotFactSchema),
    links: z.array(z.object({ skill_fact_id: z.string(), supporting_fact_id: z.string() })),
  }),
});
export type Version = z.infer<typeof versionSchema>;

const profileSchema = z.object({
  version: versionSummarySchema.nullable(),
  facts: z.array(factSchema),
  pending_review: z.number(),
});
export type Profile = z.infer<typeof profileSchema>;

// --- Calls --------------------------------------------------------------------------------------

const BASE = "/api/v1/profile";

export const PROFILE_KEYS = {
  all: ["profile"] as const,
  profile: ["profile", "summary"] as const,
  pending: ["profile", "facts", "extracted"] as const,
  documents: ["profile", "documents"] as const,
  versions: ["profile", "versions"] as const,
  version: (n: number) => ["profile", "versions", n] as const,
};

export const getProfile = () => apiGet(BASE, profileSchema);

export const listPendingFacts = () =>
  apiGet(`${BASE}/facts?status=extracted&limit=200`, factListSchema);

export const createFact = (section: Section, data: FactData) =>
  apiPost(`${BASE}/facts`, factSchema, { section, data });

export const updateFact = (id: string, data: FactData) =>
  apiPatch(`${BASE}/facts/${id}`, factSchema, { data });

export const confirmFacts = (ids: string[]) =>
  apiPost(`${BASE}/facts/confirm`, factListSchema, { ids });

export const deleteFact = (id: string) => apiDelete(`${BASE}/facts/${id}`);

export const setLinks = (skillId: string, supportingIds: string[]) =>
  apiPut(`${BASE}/facts/${skillId}/links`, factSchema, { supporting_fact_ids: supportingIds });

export const listDocuments = () => apiGet(`${BASE}/cv?limit=50`, documentListSchema);

export const uploadCv = (file: File) => apiUpload(`${BASE}/cv`, documentSchema, file);

export const rerunExtraction = (id: string) => apiPost(`${BASE}/cv/${id}/extract`, documentSchema);

export const deleteDocument = (id: string) => apiDelete(`${BASE}/cv/${id}`);

export const downloadDocument = (doc: CvDocument) =>
  apiDownload(`${BASE}/cv/${doc.id}/file`, doc.original_filename);

export const listVersions = () => apiGet(`${BASE}/versions?limit=200`, versionListSchema);

export const getVersion = (n: number) => apiGet(`${BASE}/versions/${n}`, versionSchema);

// --- Display helpers ----------------------------------------------------------------------------

function text(data: FactData, key: string): string | null {
  const value = data[key];
  return typeof value === "string" && value.trim() ? value : null;
}

export function list(data: FactData, key: string): string[] {
  const value = data[key];
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2021-03" → "Mar 2021"; "2021" stays "2021". */
export function formatPartialDate(value: string | null): string | null {
  if (!value) return null;
  const [year, month] = value.split("-");
  return month ? `${MONTHS[Number(month) - 1] ?? month} ${year}` : year;
}

function range(start: string | null, end: string | null, current = false): string | null {
  const from = formatPartialDate(start);
  const to = current ? "Present" : formatPartialDate(end);
  if (from && to) return `${from} – ${to}`;
  return from ?? to;
}

/** A one-line title and an optional detail line for any fact. */
export function describeFact(
  section: Section,
  data: FactData,
): { title: string; detail: string | null } {
  const join = (...parts: (string | null)[]) => parts.filter(Boolean).join(" · ") || null;
  switch (section) {
    case "summary":
      return { title: text(data, "text") ?? "", detail: null };
    case "experience":
      return {
        title: [text(data, "title"), text(data, "employer")].filter(Boolean).join(" at "),
        detail: join(
          range(text(data, "start_date"), text(data, "end_date"), data.is_current === true),
          text(data, "location"),
        ),
      };
    case "skill":
      return {
        title: text(data, "name") ?? "",
        detail: join(
          text(data, "proficiency"),
          text(data, "last_used") && `last used ${formatPartialDate(text(data, "last_used"))}`,
        ),
      };
    case "project":
      return {
        title: text(data, "name") ?? "",
        detail: join(
          text(data, "role"),
          range(text(data, "start_date"), text(data, "end_date")),
          list(data, "technologies").join(", ") || null,
        ),
      };
    case "education":
      return {
        title:
          join(text(data, "qualification"), text(data, "field_of_study")) ??
          text(data, "institution") ??
          "",
        detail: join(
          text(data, "qualification") || text(data, "field_of_study")
            ? text(data, "institution")
            : null,
          range(text(data, "start_date"), text(data, "end_date")),
          text(data, "grade"),
        ),
      };
    case "certification":
      return {
        title: text(data, "name") ?? "",
        detail: join(
          text(data, "issuer"),
          formatPartialDate(text(data, "issued_date")),
          text(data, "expiry_date") && `expires ${formatPartialDate(text(data, "expiry_date"))}`,
        ),
      };
  }
}

export function groupBySection<T extends { section: Section }>(items: T[]): Map<Section, T[]> {
  const groups = new Map<Section, T[]>();
  for (const section of SECTIONS) groups.set(section, []);
  for (const item of items) groups.get(item.section)?.push(item);
  return groups;
}

export function isRunActive(run: ExtractionRun | null): boolean {
  return run?.status === "queued" || run?.status === "running";
}
