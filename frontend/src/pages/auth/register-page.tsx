import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link } from "react-router";
import { z } from "zod";

import { AuthCard } from "@/components/auth/auth-card";
import { FormField } from "@/components/forms/form-field";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { emailField, MIN_PASSWORD_LENGTH, newPasswordField, register } from "@/lib/auth";
import { errorMessage } from "@/lib/errors";

const registerSchema = z
  .object({ email: emailField, password: newPasswordField, confirm: z.string() })
  .refine((v) => v.password === v.confirm, {
    path: ["confirm"],
    message: "The passwords don't match.",
  });
type RegisterValues = z.infer<typeof registerSchema>;

const signInLink = (
  <>
    Already have an account?{" "}
    <Link to="/login" className="font-medium text-foreground underline">
      Sign in
    </Link>
  </>
);

export function RegisterPage() {
  const form = useForm<RegisterValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: { email: "", password: "", confirm: "" },
  });
  const signUp = useMutation({
    mutationFn: (values: RegisterValues) => register(values.email, values.password),
  });
  const { errors } = form.formState;

  if (signUp.isSuccess) {
    return (
      <AuthCard title="Check your email" footer={signInLink}>
        <Alert variant="success">{signUp.data.message}</Alert>
        <p className="text-sm text-muted-foreground">
          The link expires in 24 hours. If nothing arrives, check your spam folder, or sign in to
          request a new link.
        </p>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Create your account"
      description="Start building a verified profile."
      footer={signInLink}
    >
      {signUp.isError && <Alert variant="destructive">{errorMessage(signUp.error)}</Alert>}
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={form.handleSubmit((values) => signUp.mutate(values))}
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
          autoComplete="new-password"
          hint={`At least ${MIN_PASSWORD_LENGTH} characters. A short phrase works well.`}
          error={errors.password?.message}
          {...form.register("password")}
        />
        <FormField
          label="Confirm password"
          type="password"
          autoComplete="new-password"
          error={errors.confirm?.message}
          {...form.register("confirm")}
        />
        <Button type="submit" disabled={signUp.isPending}>
          {signUp.isPending ? "Creating account…" : "Create account"}
        </Button>
      </form>
    </AuthCard>
  );
}
