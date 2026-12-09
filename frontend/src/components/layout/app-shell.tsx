import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LogOut } from "lucide-react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";

import { ThemeToggle } from "@/components/theme/theme-toggle";
import { Button } from "@/components/ui/button";
import { logout, SESSION_QUERY_KEY, useSession } from "@/lib/auth";

function AccountMenu() {
  const session = useSession();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const signOut = useMutation({
    mutationFn: logout,
    onSettled: () => {
      // Forget every cached response that belonged to this user.
      queryClient.clear();
      queryClient.setQueryData(SESSION_QUERY_KEY, null);
      void navigate("/login", { replace: true });
    },
  });

  if (!session.data) return null;
  return (
    <div className="flex items-center gap-2">
      <nav aria-label="Main" className="flex items-center gap-1">
        <NavLink
          to="/profile"
          className={({ isActive }) =>
            `rounded-md px-2 py-1 text-sm hover:text-foreground ${isActive ? "font-medium text-foreground" : "text-muted-foreground"}`
          }
        >
          Profile
        </NavLink>
      </nav>
      <Link
        to="/account"
        className="hidden max-w-48 truncate text-sm text-muted-foreground hover:text-foreground sm:block"
      >
        {session.data.email}
      </Link>
      <Button variant="ghost" disabled={signOut.isPending} onClick={() => signOut.mutate()}>
        <LogOut aria-hidden="true" />
        Log out
      </Button>
    </div>
  );
}

export function AppShell() {
  return (
    <div className="min-h-screen">
      <header className="border-b">
        <div className="mx-auto flex h-14 max-w-3xl items-center justify-between gap-4 px-4">
          <Link to="/" className="font-semibold">
            CareerPilot AI
          </Link>
          <div className="flex items-center gap-1">
            <AccountMenu />
            <ThemeToggle />
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-3xl px-4 py-8">
        <Outlet />
      </main>
      <footer className="mx-auto max-w-3xl px-4 pb-8 text-xs text-muted-foreground">
        <Link to="/status" className="hover:text-foreground">
          System status
        </Link>
      </footer>
    </div>
  );
}
