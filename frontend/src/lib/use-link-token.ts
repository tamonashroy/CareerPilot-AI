import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";

import { tokenFromHash } from "@/lib/auth";

/** Reads an emailed link's token once, then removes it from the address bar and history. */
export function useLinkToken(): string | null {
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => tokenFromHash(location.hash));
  useEffect(() => {
    if (location.hash) void navigate(location.pathname, { replace: true });
  }, [location.hash, location.pathname, navigate]);
  return token;
}
