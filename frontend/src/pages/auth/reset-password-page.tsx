import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link } from "react-router";
import { z } from "zod";

import { AuthCard } from "@/components/auth/auth-card";
import { FormField } from "@/components/forms/form-field";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import {
  MIN_PASSWORD_LENGTH,
  newPasswordField,
  resetPassword,
  SESSION_QUERY_KEY,
} from "@/lib/auth";
import { errorMessage } from "@/lib/errors";
import { useLinkToken } from "@/lib/use-link-token";

const schema = z
  .object({ password: newPasswordField, confirm: z.string() })
  .refine((v) => v.password === v.confirm, {
    path: ["confirm"],
    message: "The passwords don't match.",
  });
type Values = z.infer<typeof schema>;

export function ResetPasswordPage() {
  const token = useLinkToken();
  const queryClient = useQueryClient();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { password: "", confirm: "" },
  });
  const reset = useMutation({
    mutationFn: (values: Values) => resetPassword(token!, values.password),
    // Resetting signs out every session, including this browser's.
    onSuccess: () => queryClient.setQueryData(SESSION_QUERY_KEY, null),
  });
  const { errors } = form.formState;
  const linkInvalid = reset.error instanceof ApiError && reset.error.code === "invalid_token";

  if (token === null || linkInvalid) {
    return (
      <AuthCard title="Choose a new password">
        <Alert variant="destructive">
          {token === null ? "This link is incomplete." : errorMessage(reset.error)} Ask for a new
          link and use it within an hour.
        </Alert>
        <Button asChild variant="outline">
          <Link to="/forgot-password">Ask for a new link</Link>
        </Button>
      </AuthCard>
    );
  }

  if (reset.isSuccess) {
    return (
      <AuthCard title="Password changed">
        <Alert variant="success">
          Your password is changed, and you've been signed out everywhere.
        </Alert>
        <Button asChild>
          <Link to="/login">Sign in</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Choose a new password">
      {reset.isError && <Alert variant="destructive">{errorMessage(reset.error)}</Alert>}
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={form.handleSubmit((values) => reset.mutate(values))}
      >
        <FormField
          label="New password"
          type="password"
          autoComplete="new-password"
          hint={`At least ${MIN_PASSWORD_LENGTH} characters.`}
          error={errors.password?.message}
          {...form.register("password")}
        />
        <FormField
          label="Confirm new password"
          type="password"
          autoComplete="new-password"
          error={errors.confirm?.message}
          {...form.register("confirm")}
        />
        <Button type="submit" disabled={reset.isPending}>
          {reset.isPending ? "Saving…" : "Change password"}
        </Button>
      </form>
    </AuthCard>
  );
}
