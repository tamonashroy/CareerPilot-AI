import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { ApiError, apiDelete, apiDownload, apiGet, apiPost } from "@/lib/api";

export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;

export const meSchema = z.object({
  id: z.string(),
  email: z.string(),
  role: z.enum(["user", "admin"]),
  email_verified: z.boolean(),
  has_password: z.boolean(),
  google_linked: z.boolean(),
  created_at: z.string(),
});
export type Me = z.infer<typeof meSchema>;

const acceptedSchema = z.object({ status: z.literal("accepted"), message: z.string() });
const okSchema = z.object({ status: z.literal("ok") });
const providersSchema = z.object({ google: z.boolean() });

export const sessionSchema = z.object({
  id: z.string(),
  created_at: z.string(),
  last_seen_at: z.string(),
  user_agent: z.string().nullable(),
  ip_address: z.string().nullable(),
  current: z.boolean(),
});
export type SessionInfo = z.infer<typeof sessionSchema>;
const sessionListSchema = z.object({ items: z.array(sessionSchema) });

export const SESSION_QUERY_KEY = ["auth", "me"] as const;

/** The signed-in user, or null when nobody is signed in. */
export async function getMe(): Promise<Me | null> {
  try {
    return await apiGet("/api/v1/auth/me", meSchema);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

export function useSession() {
  return useQuery({ queryKey: SESSION_QUERY_KEY, queryFn: getMe, staleTime: 60_000 });
}

export const getProviders = () => apiGet("/api/v1/auth/providers", providersSchema);

export const register = (email: string, password: string) =>
  apiPost("/api/v1/auth/register", acceptedSchema, { email, password });

export const login = (email: string, password: string) =>
  apiPost("/api/v1/auth/login", meSchema, { email, password });

export const logout = () => apiPost("/api/v1/auth/logout", null);

export const verifyEmail = (token: string) =>
  apiPost("/api/v1/auth/verify-email", okSchema, { token });

export const resendVerification = (email: string) =>
  apiPost("/api/v1/auth/resend-verification", acceptedSchema, { email });

export const forgotPassword = (email: string) =>
  apiPost("/api/v1/auth/forgot-password", acceptedSchema, { email });

export const resetPassword = (token: string, password: string) =>
  apiPost("/api/v1/auth/reset-password", okSchema, { token, password });

export const listSessions = () => apiGet("/api/v1/account/sessions", sessionListSchema);

export const revokeSession = (id: string) => apiDelete(`/api/v1/account/sessions/${id}`);

export const downloadExport = () =>
  apiDownload("/api/v1/account/export", "careerpilot-export.json");

export const deleteAccount = (confirmation: { password?: string; confirm_email?: string }) =>
  apiDelete("/api/v1/account", confirmation);

/** Reads a token from a link's fragment (#token=…), which never reaches any server's logs. */
export function tokenFromHash(hash: string): string | null {
  return new URLSearchParams(hash.replace(/^#/, "")).get("token");
}

export const emailField = z.email("Enter a valid email address.").max(254);
export const newPasswordField = z
  .string()
  .min(MIN_PASSWORD_LENGTH, `Use at least ${MIN_PASSWORD_LENGTH} characters.`)
  .max(MAX_PASSWORD_LENGTH, `Use at most ${MAX_PASSWORD_LENGTH} characters.`);
