import type { RouteObject } from "react-router";

import { GuestOnly, HomeRedirect, RequireAuth } from "@/components/auth/route-guards";
import { AppShell } from "@/components/layout/app-shell";
import { AccountPage } from "@/pages/account-page";
import { ForgotPasswordPage } from "@/pages/auth/forgot-password-page";
import { LoginPage } from "@/pages/auth/login-page";
import { RegisterPage } from "@/pages/auth/register-page";
import { ResetPasswordPage } from "@/pages/auth/reset-password-page";
import { VerifyEmailPage } from "@/pages/auth/verify-email-page";
import { NotFoundPage } from "@/pages/not-found-page";
import { HistoryPage } from "@/pages/profile/history-page";
import { ImportPage } from "@/pages/profile/import-page";
import { ProfilePage } from "@/pages/profile/profile-page";
import { ReviewPage } from "@/pages/profile/review-page";
import { StatusPage } from "@/pages/status-page";

export const routes: RouteObject[] = [
  {
    element: <AppShell />,
    children: [
      { index: true, element: <HomeRedirect /> },
      { path: "status", element: <StatusPage /> },
      {
        element: <GuestOnly />,
        children: [
          { path: "login", element: <LoginPage /> },
          { path: "register", element: <RegisterPage /> },
          { path: "forgot-password", element: <ForgotPasswordPage /> },
        ],
      },
      // Reachable whether or not someone is signed in, because they come from an email link.
      { path: "verify-email", element: <VerifyEmailPage /> },
      { path: "reset-password", element: <ResetPasswordPage /> },
      {
        element: <RequireAuth />,
        children: [
          { path: "account", element: <AccountPage /> },
          { path: "profile", element: <ProfilePage /> },
          { path: "profile/import", element: <ImportPage /> },
          { path: "profile/review", element: <ReviewPage /> },
          { path: "profile/history", element: <HistoryPage /> },
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
