import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { AuthCard } from "@/components/auth/auth-card";
import { PageLoading } from "@/components/auth/route-guards";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { verifyEmail } from "@/lib/auth";
import { errorMessage } from "@/lib/errors";
import { useLinkToken } from "@/lib/use-link-token";

export function VerifyEmailPage() {
  const token = useLinkToken();
  // A query rather than an effect, so React's double render in development can't use the
  // single-use token twice.
  const verification = useQuery({
    queryKey: ["auth", "verify-email", token],
    queryFn: () => verifyEmail(token!),
    enabled: token !== null,
    retry: false,
    staleTime: Infinity,
    gcTime: Infinity,
  });

  if (token === null) {
    return (
      <AuthCard title="Confirm your email">
        <Alert variant="destructive">
          This link is incomplete. Open the link from the email again, or sign in to request a new
          one.
        </Alert>
        <Button asChild variant="outline">
          <Link to="/login">Go to sign in</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Confirm your email">
      {verification.isPending && <PageLoading label="Confirming your email address…" />}
      {verification.isSuccess && (
        <>
          <Alert variant="success">Your email address is confirmed. You can sign in now.</Alert>
          <Button asChild>
            <Link to="/login">Sign in</Link>
          </Button>
        </>
      )}
      {verification.isError && (
        <>
          <Alert variant="destructive">{errorMessage(verification.error)}</Alert>
          <p className="text-sm text-muted-foreground">
            Sign in with your email and password, and you'll be offered a new link.
          </p>
          <Button asChild variant="outline">
            <Link to="/login">Go to sign in</Link>
          </Button>
        </>
      )}
    </AuthCard>
  );
}
