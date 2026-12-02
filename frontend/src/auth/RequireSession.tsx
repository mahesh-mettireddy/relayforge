import type { ReactNode } from "react";
import { ErrorState, LoadingState } from "../components/PageState";
import { LOGIN_PATH, useSession } from "./session";

export function SignInRequired() {
  return (
    <section data-testid="sign-in-required" className="rounded-md border border-line bg-surface p-6">
      <h2 className="text-base font-semibold">Sign in required</h2>
      <p className="mt-2 text-muted">This page shows data from the backend and needs a session.</p>
      {/* A full navigation: the server answers with a redirect to the identity provider. */}
      <a href={LOGIN_PATH} className="mt-3 inline-flex min-h-8 items-center rounded-md border border-focus px-3 font-medium underline">
        Sign in
      </a>
    </section>
  );
}

/** Renders children only for an authenticated session. Every other state is explicit (UI_UX_SPEC section 5). */
export function RequireSession({ children }: { children: ReactNode }) {
  const session = useSession();
  switch (session.status) {
    case "loading":
      return <LoadingState label="Checking your session" />;
    case "unauthenticated":
      return <SignInRequired />;
    case "error":
      return (
        <div data-testid="session-error">
          <ErrorState requestId={session.error.requestId} onRetry={session.retry} />
        </div>
      );
    case "authenticated":
      return <>{children}</>;
  }
}
