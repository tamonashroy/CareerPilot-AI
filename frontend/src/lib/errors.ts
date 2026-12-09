import { ApiError } from "@/lib/api";

/** A message that's safe and useful to show for any error. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "Something went wrong. Please try again.";
}
