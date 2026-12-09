import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, Link2, Pencil, Plus, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { PageLoading } from "@/components/auth/route-guards";
import { FactForm } from "@/components/profile/fact-form";
import { FactView } from "@/components/profile/fact-view";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/errors";
import {
  createFact,
  deleteFact,
  describeFact,
  getProfile,
  groupBySection,
  PROFILE_KEYS,
  SECTION_LABELS,
  setLinks,
  SUPPORTING_SECTIONS,
  updateFact,
  type Fact,
  type Section,
} from "@/lib/profile";

function useInvalidateProfile() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: PROFILE_KEYS.all });
}

function LinkEditor({
  skill,
  candidates,
  onDone,
}: {
  skill: Fact;
  candidates: Fact[];
  onDone: () => void;
}) {
  const invalidate = useInvalidateProfile();
  const [selected, setSelected] = useState(new Set(skill.linked_fact_ids));
  const save = useMutation({
    mutationFn: () => setLinks(skill.id, [...selected]),
    onSuccess: async () => {
      await invalidate();
      onDone();
    },
  });
  const toggle = (id: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <fieldset className="flex flex-col gap-2 rounded-md border p-3">
      <legend className="px-1 text-sm font-medium">
        Where did you use {String(skill.data.name ?? "this skill")}?
      </legend>
      {candidates.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Add experience, projects, education or certifications first.
        </p>
      ) : (
        candidates.map((fact) => (
          <label key={fact.id} className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-0.5 size-4"
              checked={selected.has(fact.id)}
              onChange={() => toggle(fact.id)}
            />
            <span>
              {describeFact(fact.section, fact.data).title}
              <span className="text-muted-foreground">
                {" "}
                · {SECTION_LABELS[fact.section].singular}
              </span>
            </span>
          </label>
        ))
      )}
      {save.isError && <Alert variant="destructive">{errorMessage(save.error)}</Alert>}
      <div className="flex gap-2">
        <Button disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save evidence"}
        </Button>
        <Button variant="outline" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </fieldset>
  );
}

function FactRow({ fact, all }: { fact: Fact; all: Fact[] }) {
  const invalidate = useInvalidateProfile();
  const [mode, setMode] = useState<"view" | "edit" | "links">("view");
  const remove = useMutation({ mutationFn: () => deleteFact(fact.id), onSuccess: invalidate });
  const label =
    describeFact(fact.section, fact.data).title || SECTION_LABELS[fact.section].singular;
  const evidence = all.filter((f) => fact.linked_fact_ids.includes(f.id));

  if (mode === "edit") {
    return (
      <li className="py-3">
        <FactForm
          section={fact.section}
          initial={fact.data}
          submitLabel="Save changes"
          onSubmit={async (data) => {
            await updateFact(fact.id, data);
            await invalidate();
            setMode("view");
          }}
          onCancel={() => setMode("view")}
        />
      </li>
    );
  }

  return (
    <li className="flex flex-col gap-2 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <FactView section={fact.section} data={fact.data} />
          {fact.section === "skill" && evidence.length > 0 && (
            <p className="mt-1 text-xs text-muted-foreground">
              Used in: {evidence.map((f) => describeFact(f.section, f.data).title).join("; ")}
            </p>
          )}
        </div>
        <div className="flex shrink-0 gap-1">
          {fact.section === "skill" && (
            <Button
              variant="ghost"
              size="icon"
              aria-label={`Link evidence for ${label}`}
              onClick={() => setMode("links")}
            >
              <Link2 aria-hidden="true" />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Edit ${label}`}
            onClick={() => setMode("edit")}
          >
            <Pencil aria-hidden="true" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-label={`Delete ${label}`}
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm(`Delete "${label}" from your profile?`)) remove.mutate();
            }}
          >
            <Trash2 aria-hidden="true" />
          </Button>
        </div>
      </div>
      {remove.isError && <Alert variant="destructive">{errorMessage(remove.error)}</Alert>}
      {mode === "links" && (
        <LinkEditor
          skill={fact}
          candidates={all.filter((f) => SUPPORTING_SECTIONS.includes(f.section))}
          onDone={() => setMode("view")}
        />
      )}
    </li>
  );
}

function SectionCard({ section, facts, all }: { section: Section; facts: Fact[]; all: Fact[] }) {
  const invalidate = useInvalidateProfile();
  const [adding, setAdding] = useState(false);
  const labels = SECTION_LABELS[section];
  const canAdd = section !== "summary" || facts.length === 0;
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle>{labels.plural}</CardTitle>
        {canAdd && !adding && (
          <Button variant="outline" onClick={() => setAdding(true)}>
            <Plus aria-hidden="true" />
            Add {labels.singular}
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {adding && (
          <div className="mb-3 rounded-md border p-3">
            <FactForm
              section={section}
              submitLabel={`Add ${labels.singular}`}
              onSubmit={async (data) => {
                await createFact(section, data);
                await invalidate();
                setAdding(false);
              }}
              onCancel={() => setAdding(false)}
            />
          </div>
        )}
        {facts.length === 0 && !adding ? (
          <p className="text-sm text-muted-foreground">Nothing here yet.</p>
        ) : (
          <ul className="divide-y">
            {facts.map((fact) => (
              <FactRow key={fact.id} fact={fact} all={all} />
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function ProfilePage() {
  const profile = useQuery({ queryKey: PROFILE_KEYS.profile, queryFn: getProfile });

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Your profile</h1>
          <p className="text-sm text-muted-foreground">
            Only what you confirm here is ever used in CVs, cover letters or answers.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" asChild>
            <Link to="/profile/import">
              <Upload aria-hidden="true" />
              Import a CV
            </Link>
          </Button>
          <Button variant="outline" asChild>
            <Link to="/profile/history">
              <History aria-hidden="true" />
              History
            </Link>
          </Button>
        </div>
      </div>

      {profile.isPending && <PageLoading label="Loading your profile…" />}
      {profile.isError && (
        <div className="flex flex-col items-start gap-2">
          <Alert variant="destructive">{errorMessage(profile.error)}</Alert>
          <Button variant="outline" onClick={() => void profile.refetch()}>
            Try again
          </Button>
        </div>
      )}
      {profile.isSuccess && (
        <>
          {profile.data.pending_review > 0 && (
            <Alert>
              {profile.data.pending_review === 1
                ? "1 fact from your CV is waiting for review. "
                : `${profile.data.pending_review} facts from your CV are waiting for review. `}
              <Link to="/profile/review" className="font-medium underline">
                Review them
              </Link>
            </Alert>
          )}
          {profile.data.facts.length === 0 && profile.data.pending_review === 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Start your profile</CardTitle>
                <CardDescription>
                  Import your CV to get a draft you can check fact by fact, or add entries by hand
                  below.
                </CardDescription>
              </CardHeader>
            </Card>
          )}
          <p className="text-sm text-muted-foreground">
            {profile.data.version
              ? `Version ${profile.data.version.version_number} · ${profile.data.version.change_summary}`
              : "No confirmed facts yet."}
          </p>
          {[...groupBySection(profile.data.facts)].map(([section, facts]) => (
            <SectionCard key={section} section={section} facts={facts} all={profile.data.facts} />
          ))}
        </>
      )}
    </div>
  );
}
