import { CircleCheck, CircleHelp, RefreshCw, History, WifiOff } from "lucide-react";
import { useSyncExternalStore } from "react";

/** UI-28. `unknown` is shown until a real stream or response source exists. It is never shown as Connected. */
export type ConnectionState = "connected" | "reconnecting" | "offline" | "stale" | "unknown";

const VIEW = {
  connected: { label: "Connected", Icon: CircleCheck },
  reconnecting: { label: "Reconnecting", Icon: RefreshCw },
  offline: { label: "Offline", Icon: WifiOff },
  stale: { label: "Stale", Icon: History },
  unknown: { label: "Not connected", Icon: CircleHelp },
} as const;

const subscribe = (cb: () => void) => {
  window.addEventListener("online", cb);
  window.addEventListener("offline", cb);
  return () => {
    window.removeEventListener("online", cb);
    window.removeEventListener("offline", cb);
  };
};

export function ConnectionStatus({ state, lastEventAt }: { state?: ConnectionState; lastEventAt?: string }) {
  const online = useSyncExternalStore(subscribe, () => navigator.onLine);
  const effective: ConnectionState = !online ? "offline" : (state ?? "unknown");
  const { label, Icon } = VIEW[effective];
  return (
    <div role="status" className="flex items-center gap-1 text-xs" data-connection={effective}>
      <Icon aria-hidden="true" size={14} />
      <span>{label}</span>
      <span className="text-muted">{lastEventAt ? `Last event ${lastEventAt}` : "No events yet"}</span>
    </div>
  );
}
