import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { PageLoading } from "@/components/auth/route-guards";
import { FactView } from "@/components/profile/fact-view";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/errors";
import {
  getVersion,
  groupBySection,
  listVersions,
  PROFILE_KEYS,
  SECTION_LABELS,
} from "@/lib/profile";

function formatDate(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function Snapshot({ number }: { number: number }) {
  const version = useQuery({
    queryKey: PROFILE_KEYS.version(number),
    queryFn: () => getVersion(number),
  });
  if (version.isPending) return <PageLoading label="Loading version…" />;
  if (version.isError) return <Alert variant="destructive">{errorMessage(version.error)}</Alert>;
  const facts = version.data.snapshot.facts;
  if (facts.length === 0) {
    return <p className="text-sm text-muted-foreground">No confirmed facts in this version.</p>;
  }
  return (
    <div className="flex flex-col gap-4">
      {[...groupBySection(facts)]
        .filter(([, items]) => items.length > 0)
        .map(([section, items]) => (
          <section key={section} aria-label={SECTION_LABELS[section].plural}>
            <h3 className="mb-1 text-sm font-semibold">{SECTION_LABELS[section].plural}</h3>
            <ul className="flex flex-col gap-2">
              {items.map((fact) => (
                <li key={fact.id}>
                  <FactView section={fact.section} data={fact.data} />
                </li>
              ))}
            </ul>
          </section>
        ))}
    </div>
  );
}

export function HistoryPage() {
  const versions = useQuery({ queryKey: PROFILE_KEYS.versions, queryFn: listVersions });
  const [open, setOpen] = useState<number | null>(null);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <p className="text-sm">
          <Link to="/profile" className="text-muted-foreground hover:text-foreground">
            ← Profile
          </Link>
        </p>
        <h1 className="text-2xl font-semibold">Profile history</h1>
        <p className="text-sm text-muted-foreground">
          Every change to your confirmed profile is saved as a version. Generated documents record
          which version they used.
        </p>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Versions</CardTitle>
        </CardHeader>
        <CardContent>
          {versions.isPending && <PageLoading label="Loading history…" />}
          {versions.isError && (
            <div className="flex flex-col items-start gap-2">
              <Alert variant="destructive">{errorMessage(versions.error)}</Alert>
              <Button variant="outline" onClick={() => void versions.refetch()}>
                Try again
              </Button>
            </div>
          )}
          {versions.isSuccess && versions.data.items.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No versions yet. Confirm a fact or add one to start your history.
            </p>
          )}
          {versions.isSuccess && versions.data.items.length > 0 && (
            <ol className="divide-y">
              {versions.data.items.map((v) => (
                <li key={v.version_number} className="flex flex-col gap-3 py-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="text-sm">
                      <p className="font-medium">Version {v.version_number}</p>
                      <p className="text-muted-foreground">
                        {v.change_summary} · {formatDate(v.created_at)}
                      </p>
                    </div>
                    <Button
                      variant="outline"
                      aria-expanded={open === v.version_number}
                      onClick={() => setOpen(open === v.version_number ? null : v.version_number)}
                    >
                      {open === v.version_number ? "Hide" : "View"}
                    </Button>
                  </div>
                  {open === v.version_number && <Snapshot number={v.version_number} />}
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
