import { LoaderCircle } from "lucide-react";
import { Navigate, Outlet, useLocation } from "react-router";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/auth";
import { errorMessage } from "@/lib/errors";

export function PageLoading({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
      <LoaderCircle aria-hidden="true" className="size-4 animate-spin" />
      {label}
    </div>
  );
}

function SessionError({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <div className="flex flex-col items-start gap-4">
      <Alert variant="destructive">{errorMessage(error)}</Alert>
      <Button variant="outline" onClick={retry}>
        Try again
      </Button>
    </div>
  );
}

/** Shows its child routes only to signed-in users; everyone else goes to sign-in and back. */
export function RequireAuth() {
  const session = useSession();
  const location = useLocation();
  if (session.isPending) return <PageLoading />;
  if (session.isError)
    return <SessionError error={session.error} retry={() => void session.refetch()} />;
  if (session.data === null) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return <Outlet />;
}

/** Sign-in and sign-up pages: a signed-in user goes straight to their account. */
export function GuestOnly() {
  const session = useSession();
  if (session.isPending) return <PageLoading />;
  if (session.data) return <Navigate to="/account" replace />;
  return <Outlet />;
}

export function HomeRedirect() {
  const session = useSession();
  if (session.isPending) return <PageLoading />;
  if (session.isError)
    return <SessionError error={session.error} retry={() => void session.refetch()} />;
  return <Navigate to={session.data ? "/account" : "/login"} replace />;
}
