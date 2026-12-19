import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, X } from "lucide-react";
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
  confirmFacts,
  deleteFact,
  describeFact,
  groupBySection,
  listPendingFacts,
  PROFILE_KEYS,
  SECTION_LABELS,
  updateFact,
  type Fact,
  type Section,
} from "@/lib/profile";

function useInvalidate() {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: PROFILE_KEYS.all });
}

function PendingFact({ fact }: { fact: Fact }) {
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState(false);
  const confirm = useMutation({ mutationFn: () => confirmFacts([fact.id]), onSuccess: invalidate });
  const discard = useMutation({ mutationFn: () => deleteFact(fact.id), onSuccess: invalidate });
  const busy = confirm.isPending || discard.isPending;
  const label =
    describeFact(fact.section, fact.data).title || SECTION_LABELS[fact.section].singular;
  const error = confirm.error ?? discard.error;

  return (
    <li className="flex flex-col gap-3 py-4">
      {editing ? (
        <FactForm
          section={fact.section}
          initial={fact.data}
          submitLabel="Save and confirm"
          onSubmit={async (data) => {
            await updateFact(fact.id, data);
            await confirmFacts([fact.id]);
            await invalidate();
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <FactView section={fact.section} data={fact.data} />
      )}
      {fact.source_text && (
        <figure className="rounded-md border-l-4 border-primary/40 bg-muted px-3 py-2 text-sm">
          <figcaption className="text-xs text-muted-foreground">From your CV</figcaption>
          <blockquote className="whitespace-pre-line">{fact.source_text}</blockquote>
        </figure>
      )}
      {error && <Alert variant="destructive">{errorMessage(error)}</Alert>}
      {!editing && (
        <div className="flex flex-wrap gap-2">
          <Button disabled={busy} onClick={() => confirm.mutate()} aria-label={`Confirm ${label}`}>
            <Check aria-hidden="true" />
            Confirm
          </Button>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => setEditing(true)}
            aria-label={`Edit ${label}`}
          >
            <Pencil aria-hidden="true" />
            Edit
          </Button>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => discard.mutate()}
            aria-label={`Discard ${label}`}
          >
            <X aria-hidden="true" />
            Discard
          </Button>
        </div>
      )}
    </li>
  );
}

function SectionReview({ section, facts }: { section: Section; facts: Fact[] }) {
  const invalidate = useInvalidate();
  const confirmAll = useMutation({
    mutationFn: () => confirmFacts(facts.map((f) => f.id)),
    onSuccess: invalidate,
  });
  const label = SECTION_LABELS[section].plural;
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <CardTitle>
          {label} <span className="text-muted-foreground">({facts.length})</span>
        </CardTitle>
        {facts.length > 1 && (
          <Button
            variant="outline"
            disabled={confirmAll.isPending}
            onClick={() => confirmAll.mutate()}
          >
            <Check aria-hidden="true" />
            Confirm all {facts.length}
          </Button>
        )}
      </CardHeader>
      <CardContent>
        {confirmAll.isError && (
          <Alert variant="destructive">{errorMessage(confirmAll.error)}</Alert>
        )}
        <ul className="divide-y">
          {facts.map((fact) => (
            <PendingFact key={fact.id} fact={fact} />
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export function ReviewPage() {
  const pending = useQuery({ queryKey: PROFILE_KEYS.pending, queryFn: listPendingFacts });

  return (
    <div className="flex flex-col gap-6">
      <div>
        <p className="text-sm">
          <Link to="/profile" className="text-muted-foreground hover:text-foreground">
            ← Profile
          </Link>
        </p>
        <h1 className="text-2xl font-semibold">Review your CV's facts</h1>
        <p className="text-sm text-muted-foreground">
          Check each fact against the passage it came from. Confirm what's right, fix what isn't,
          and discard anything you don't want used.
        </p>
      </div>

      {pending.isPending && <PageLoading label="Loading facts to review…" />}
      {pending.isError && (
        <div className="flex flex-col items-start gap-2">
          <Alert variant="destructive">{errorMessage(pending.error)}</Alert>
          <Button variant="outline" onClick={() => void pending.refetch()}>
            Try again
          </Button>
        </div>
      )}
      {pending.isSuccess && pending.data.items.length === 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Nothing to review</CardTitle>
            <CardDescription>
              <Link to="/profile/import" className="underline">
                Import a CV
              </Link>{" "}
              to get a draft, or go to{" "}
              <Link to="/profile" className="underline">
                your profile
              </Link>
              .
            </CardDescription>
          </CardHeader>
        </Card>
      )}
      {pending.isSuccess &&
        [...groupBySection(pending.data.items)]
          .filter(([, facts]) => facts.length > 0)
          .map(([section, facts]) => (
            <SectionReview key={section} section={section} facts={facts} />
          ))}
    </div>
  );
}
