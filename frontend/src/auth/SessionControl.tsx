import { LogIn, LogOut } from "lucide-react";
import { LOGIN_PATH, useSession } from "../session/SessionProvider";

/** Header control: state of the session and the sign in or sign out action. */
export function SessionControl() {
  const { status, signOut, signOutState } = useSession();
  const btn = "inline-flex min-h-8 items-center gap-2 rounded-md border border-line px-3";
  switch (status) {
    case "loading":
      return <span role="status" className="text-xs text-muted">Checking session</span>;
    case "unauthenticated":
      return (
        <a href={LOGIN_PATH} className={btn}>
          <LogIn aria-hidden="true" size={14} />
          <span>Sign in</span>
        </a>
      );
    case "unavailable":
    case "error":
      return <span role="status" className="text-xs text-muted">Session unavailable</span>;
    case "authenticated":
      return (
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted">Signed in</span>
          <button type="button" onClick={() => void signOut()} disabled={signOutState === "pending"} className={btn}>
            <LogOut aria-hidden="true" size={14} />
            <span>{signOutState === "pending" ? "Signing out" : "Sign out"}</span>
          </button>
          {signOutState === "failed" ? <span role="alert" className="text-xs text-danger">Sign out failed. You are still signed in.</span> : null}
        </div>
      );
  }
}
