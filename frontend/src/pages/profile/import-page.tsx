import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, RotateCw, Trash2, Upload } from "lucide-react";
import { useId, useRef, useState, type DragEvent } from "react";
import { Link } from "react-router";

import { PageLoading } from "@/components/auth/route-guards";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { errorMessage } from "@/lib/errors";
import {
  deleteDocument,
  downloadDocument,
  isRunActive,
  listDocuments,
  PROFILE_KEYS,
  rerunExtraction,
  uploadCv,
  type CvDocument,
} from "@/lib/profile";

export const MAX_CV_BYTES = 10 * 1024 * 1024;
const ACCEPT =
  ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const POLL_MS = 2000;

/** Checks that can be done before uploading. The server checks the content itself. */
export function precheck(file: File): string | null {
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_CV_BYTES) return "The file is larger than 10 MB.";
  if (!/\.(pdf|docx)$/i.test(file.name)) return "Upload your CV as a PDF or a .docx file.";
  return null;
}

function formatSize(bytes: number): string {
  return bytes < 1024 * 1024
    ? `${Math.ceil(bytes / 1024)} KB`
    : `${(bytes / 1048576).toFixed(1)} MB`;
}

function RunStatus({ doc }: { doc: CvDocument }) {
  const run = doc.latest_run;
  if (!run) return <Badge>Not processed</Badge>;
  switch (run.status) {
    case "queued":
      return <Badge variant="progress">Waiting to start…</Badge>;
    case "running":
      return <Badge variant="progress">Reading your CV…</Badge>;
    case "failed":
      return <Badge variant="destructive">Failed</Badge>;
    case "succeeded":
      return <Badge variant="success">Done</Badge>;
  }
}

function DocumentRow({ doc }: { doc: CvDocument }) {
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: PROFILE_KEYS.all });
  const rerun = useMutation({ mutationFn: () => rerunExtraction(doc.id), onSuccess: invalidate });
  const remove = useMutation({ mutationFn: () => deleteDocument(doc.id), onSuccess: invalidate });
  const download = useMutation({ mutationFn: () => downloadDocument(doc) });
  const run = doc.latest_run;
  const active = isRunActive(run);
  const error = rerun.error ?? remove.error ?? download.error;

  return (
    <li className="flex flex-col gap-2 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 gap-3">
          <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0 text-sm">
            <p className="truncate font-medium">{doc.original_filename}</p>
            <p className="text-muted-foreground">
              {doc.file_type.toUpperCase()} · {formatSize(doc.size_bytes)} · uploaded{" "}
              {new Date(doc.created_at).toLocaleDateString()}
            </p>
          </div>
        </div>
        <RunStatus doc={doc} />
      </div>

      {run?.status === "failed" && run.error_message && (
        <Alert variant="destructive">{run.error_message}</Alert>
      )}
      {run?.status === "succeeded" && (
        <p className="text-sm">
          Found {run.facts_created ?? 0} {run.facts_created === 1 ? "fact" : "facts"}.
          {(run.facts_dropped ?? 0) > 0 &&
            ` Left out ${run.facts_dropped} the AI couldn't match to your CV's text.`}{" "}
          {(run.facts_created ?? 0) > 0 && (
            <Link to="/profile/review" className="font-medium underline">
              Review them
            </Link>
          )}
        </p>
      )}
      {error && <Alert variant="destructive">{errorMessage(error)}</Alert>}

      <div className="flex flex-wrap gap-2">
        <Button
          variant="outline"
          disabled={active || rerun.isPending}
          onClick={() => {
            const ok =
              run?.status !== "succeeded" ||
              window.confirm(
                "Read this CV again? Facts from it that you haven't reviewed yet will be replaced. Confirmed facts stay.",
              );
            if (ok) rerun.mutate();
          }}
        >
          <RotateCw aria-hidden="true" />
          {run?.status === "failed" ? "Try again" : "Read again"}
        </Button>
        <Button variant="outline" disabled={download.isPending} onClick={() => download.mutate()}>
          <Download aria-hidden="true" />
          Original
        </Button>
        <Button
          variant="outline"
          disabled={active || remove.isPending}
          onClick={() => {
            if (
              window.confirm(
                `Delete ${doc.original_filename}? Its unreviewed facts go too; confirmed facts stay.`,
              )
            )
              remove.mutate();
          }}
        >
          <Trash2 aria-hidden="true" />
          Delete
        </Button>
      </div>
    </li>
  );
}

function UploadCard() {
  const queryClient = useQueryClient();
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const upload = useMutation({
    mutationFn: uploadCv,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: PROFILE_KEYS.all }),
  });

  const choose = (file: File | undefined) => {
    if (!file) return;
    const issue = precheck(file);
    setProblem(issue);
    upload.reset();
    if (!issue) upload.mutate(file);
    if (input.current) input.current.value = "";
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    choose(event.dataTransfer.files[0]);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload your CV</CardTitle>
        <CardDescription>
          PDF or Word (.docx), up to 10 MB. We keep the original untouched. AI reads it into a
          draft, and nothing is added to your profile until you confirm it.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`flex flex-col items-center gap-3 rounded-md border border-dashed p-6 text-center text-sm ${
            dragging ? "border-primary bg-accent" : ""
          }`}
        >
          <Upload aria-hidden="true" className="size-6 text-muted-foreground" />
          <p className="text-muted-foreground">Drop your CV here, or</p>
          <input
            ref={input}
            id={inputId}
            type="file"
            accept={ACCEPT}
            className="sr-only"
            onChange={(event) => choose(event.target.files?.[0])}
          />
          <Button asChild variant="outline" disabled={upload.isPending}>
            <label htmlFor={inputId} className="cursor-pointer">
              {upload.isPending ? "Uploading…" : "Choose a file"}
            </label>
          </Button>
        </div>
        {problem && <Alert variant="destructive">{problem}</Alert>}
        {upload.isError && <Alert variant="destructive">{errorMessage(upload.error)}</Alert>}
        {upload.isSuccess && (
          <Alert variant="success">
            {upload.data.latest_run && isRunActive(upload.data.latest_run)
              ? "Uploaded. We're reading it now; this can take 10 to 15 minutes with a local AI model, or a minute or two with a hosted one."
              : "You've uploaded this file before, so here it is again."}
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

export function ImportPage() {
  const documents = useQuery({
    queryKey: PROFILE_KEYS.documents,
    queryFn: listDocuments,
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => isRunActive(d.latest_run)) ? POLL_MS : false,
  });

  return (
    <div className="flex flex-col gap-6">
      <div>
        <p className="text-sm">
          <Link to="/profile" className="text-muted-foreground hover:text-foreground">
            ← Profile
          </Link>
        </p>
        <h1 className="text-2xl font-semibold">Import a CV</h1>
      </div>
      <UploadCard />
      <Card>
        <CardHeader>
          <CardTitle>Your uploads</CardTitle>
        </CardHeader>
        <CardContent>
          {documents.isPending && <PageLoading label="Loading uploads…" />}
          {documents.isError && (
            <div className="flex flex-col items-start gap-2">
              <Alert variant="destructive">{errorMessage(documents.error)}</Alert>
              <Button variant="outline" onClick={() => void documents.refetch()}>
                Try again
              </Button>
            </div>
          )}
          {documents.isSuccess && documents.data.items.length === 0 && (
            <p className="text-sm text-muted-foreground">You haven't uploaded a CV yet.</p>
          )}
          {documents.isSuccess && documents.data.items.length > 0 && (
            <ul className="divide-y" aria-live="polite">
              {documents.data.items.map((doc) => (
                <DocumentRow key={doc.id} doc={doc} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
