import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Monitor, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import { PageLoading } from "@/components/auth/route-guards";
import { FormField } from "@/components/forms/form-field";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  deleteAccount,
  downloadExport,
  listSessions,
  revokeSession,
  SESSION_QUERY_KEY,
  useSession,
  type Me,
  type SessionInfo,
} from "@/lib/auth";
import { errorMessage } from "@/lib/errors";

const SESSIONS_QUERY_KEY = ["account", "sessions"] as const;

function formatDate(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function signInMethods(me: Me): string {
  const methods = [me.has_password && "Email and password", me.google_linked && "Google"];
  return methods.filter(Boolean).join(", ") || "None";
}

function DetailsCard({ me }: { me: Me }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Your account</CardTitle>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
          <dt className="text-muted-foreground">Email</dt>
          <dd>{me.email}</dd>
          <dt className="text-muted-foreground">Sign-in methods</dt>
          <dd>{signInMethods(me)}</dd>
          <dt className="text-muted-foreground">Member since</dt>
          <dd>{formatDate(me.created_at)}</dd>
          {me.role === "admin" && (
            <>
              <dt className="text-muted-foreground">Role</dt>
              <dd>Admin</dd>
            </>
          )}
        </dl>
      </CardContent>
    </Card>
  );
}

function SessionRow({ session }: { session: SessionInfo }) {
  const queryClient = useQueryClient();
  const revoke = useMutation({
    mutationFn: () => revokeSession(session.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY }),
  });
  return (
    <li className="flex items-start justify-between gap-4 py-3">
      <div className="flex min-w-0 gap-3">
        <Monitor aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0 text-sm">
          <p className="truncate font-medium">{session.user_agent ?? "Unknown browser"}</p>
          <p className="text-muted-foreground">
            {session.current ? "This browser" : `Last active ${formatDate(session.last_seen_at)}`}
            {session.ip_address && ` · ${session.ip_address}`}
          </p>
          {revoke.isError && <p className="text-destructive">{errorMessage(revoke.error)}</p>}
        </div>
      </div>
      {!session.current && (
        <Button
          variant="outline"
          disabled={revoke.isPending}
          onClick={() => revoke.mutate()}
          aria-label={`Sign out ${session.user_agent ?? "unknown browser"}`}
        >
          Sign out
        </Button>
      )}
    </li>
  );
}

function SessionsCard() {
  const sessions = useQuery({ queryKey: SESSIONS_QUERY_KEY, queryFn: listSessions });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Where you're signed in</CardTitle>
        <CardDescription>Sign out of any browser you don't recognise.</CardDescription>
      </CardHeader>
      <CardContent>
        {sessions.isPending && <PageLoading label="Loading sessions…" />}
        {sessions.isError && (
          <div className="flex flex-col items-start gap-2">
            <Alert variant="destructive">{errorMessage(sessions.error)}</Alert>
            <Button variant="outline" onClick={() => void sessions.refetch()}>
              Try again
            </Button>
          </div>
        )}
        {sessions.isSuccess && sessions.data.items.length === 0 && (
          <p className="text-sm text-muted-foreground">No active sessions.</p>
        )}
        {sessions.isSuccess && sessions.data.items.length > 0 && (
          <ul className="divide-y">
            {sessions.data.items.map((s) => (
              <SessionRow key={s.id} session={s} />
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function ExportCard() {
  const download = useMutation({ mutationFn: downloadExport });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Your data</CardTitle>
        <CardDescription>Download everything we store about your account, as JSON.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col items-start gap-2">
        <Button variant="outline" disabled={download.isPending} onClick={() => download.mutate()}>
          <Download aria-hidden="true" />
          {download.isPending ? "Preparing…" : "Download my data"}
        </Button>
        {download.isError && <Alert variant="destructive">{errorMessage(download.error)}</Alert>}
      </CardContent>
    </Card>
  );
}

function DeleteCard({ me }: { me: Me }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [confirmation, setConfirmation] = useState("");
  const remove = useMutation({
    mutationFn: () =>
      deleteAccount(me.has_password ? { password: confirmation } : { confirm_email: confirmation }),
    onSuccess: () => {
      queryClient.clear();
      queryClient.setQueryData(SESSION_QUERY_KEY, null);
      void navigate("/login", { replace: true });
    },
  });

  return (
    <Card className="border-destructive/50">
      <CardHeader>
        <CardTitle>Delete account</CardTitle>
        <CardDescription>
          This permanently deletes your account and all its data. It can't be undone.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col items-start gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            remove.mutate();
          }}
        >
          <div className="w-full max-w-sm">
            <FormField
              label={me.has_password ? "Your password" : "Type your email address to confirm"}
              type={me.has_password ? "password" : "email"}
              autoComplete={me.has_password ? "current-password" : "off"}
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
            />
          </div>
          {remove.isError && <Alert variant="destructive">{errorMessage(remove.error)}</Alert>}
          <Button
            type="submit"
            className="bg-destructive text-white hover:bg-destructive/90"
            disabled={!confirmation || remove.isPending}
          >
            <Trash2 aria-hidden="true" />
            {remove.isPending ? "Deleting…" : "Delete my account"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

export function AccountPage() {
  const session = useSession();
  // RequireAuth only renders this page once the session has loaded.
  const me = session.data;
  if (!me) return <PageLoading />;
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">Account</h1>
      <DetailsCard me={me} />
      <SessionsCard />
      <ExportCard />
      <DeleteCard me={me} />
    </div>
  );
}
