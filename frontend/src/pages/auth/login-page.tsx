import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { z } from "zod";

import { AuthCard } from "@/components/auth/auth-card";
import { FormField } from "@/components/forms/form-field";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import {
  emailField,
  getProviders,
  login,
  MAX_PASSWORD_LENGTH,
  resendVerification,
  SESSION_QUERY_KEY,
} from "@/lib/auth";
import { errorMessage } from "@/lib/errors";

const loginSchema = z.object({
  email: emailField,
  password: z.string().min(1, "Enter your password.").max(MAX_PASSWORD_LENGTH),
});
type LoginValues = z.infer<typeof loginSchema>;

function ResendVerification({ email }: { email: string }) {
  const resend = useMutation({ mutationFn: () => resendVerification(email) });
  if (resend.isSuccess) return <Alert variant="success">{resend.data.message}</Alert>;
  return (
    <Alert variant="destructive" className="flex flex-col items-start gap-2">
      <span>Please confirm your email address first.</span>
      <Button
        variant="outline"
        size="default"
        disabled={resend.isPending}
        onClick={() => resend.mutate()}
      >
        {resend.isPending ? "Sending…" : "Send a new confirmation link"}
      </Button>
      {resend.isError && <span>{errorMessage(resend.error)}</span>}
    </Alert>
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const providers = useQuery({ queryKey: ["auth", "providers"], queryFn: getProviders });
  const form = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  });

  const signIn = useMutation({
    mutationFn: (values: LoginValues) => login(values.email, values.password),
    onSuccess: (me) => {
      queryClient.setQueryData(SESSION_QUERY_KEY, me);
      const from = (location.state as { from?: string } | null)?.from;
      void navigate(from && from.startsWith("/") ? from : "/account", { replace: true });
    },
  });

  const notVerified =
    signIn.error instanceof ApiError && signIn.error.code === "email_not_verified";
  const { errors } = form.formState;

  return (
    <AuthCard
      title="Sign in"
      description="Welcome back to CareerPilot AI."
      footer={
        <>
          New here?{" "}
          <Link to="/register" className="font-medium text-foreground underline">
            Create an account
          </Link>
        </>
      }
    >
      {searchParams.get("error") === "google" && (
        <Alert variant="destructive">Google sign-in didn't work. Please try again.</Alert>
      )}
      {notVerified ? (
        <ResendVerification email={form.getValues("email")} />
      ) : (
        signIn.isError && <Alert variant="destructive">{errorMessage(signIn.error)}</Alert>
      )}
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={form.handleSubmit((values) => signIn.mutate(values))}
      >
        <FormField
          label="Email"
          type="email"
          autoComplete="email"
          error={errors.email?.message}
          {...form.register("email")}
        />
        <FormField
          label="Password"
          type="password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...form.register("password")}
        />
        <Button type="submit" disabled={signIn.isPending}>
          {signIn.isPending ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <Link to="/forgot-password" className="text-sm underline">
        Forgot your password?
      </Link>
      {providers.data?.google && (
        <>
          <div className="text-center text-xs text-muted-foreground">or</div>
          <Button asChild variant="outline">
            {/* A full page load, because the browser has to go to Google and back. */}
            <a href="/api/v1/auth/google/start">Continue with Google</a>
          </Button>
        </>
      )}
    </AuthCard>
  );
}
