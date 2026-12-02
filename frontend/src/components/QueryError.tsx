import { Link } from "react-router";
import { SignInRequired } from "../auth/RequireSession";
import { isApiRequestError } from "../api/errors";
import { ErrorState, ForbiddenState, NotFoundState } from "./PageState";

/** Maps a failed query to the cross-cutting states. 403 and 404 reveal nothing about existence (UI-37). */
export function QueryError({ error, onRetry, backTo }: { error: unknown; onRetry?: () => void; backTo?: { to: string; label: string } }) {
  if (!isApiRequestError(error)) return <ErrorState onRetry={onRetry} />;
  switch (error.display.kind) {
    case "unauthenticated":
      return <SignInRequired />;
    case "forbidden":
      return <ForbiddenState />;
    case "not_found":
      return <NotFoundState backTo={backTo ? <Link to={backTo.to} className="underline">{backTo.label}</Link> : undefined} />;
    default:
      return <ErrorState requestId={error.display.requestId} onRetry={error.display.retryable === false ? undefined : onRetry} />;
  }
}
