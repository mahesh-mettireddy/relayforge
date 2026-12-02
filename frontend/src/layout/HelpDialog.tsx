import { useId } from "react";
import { Dialog } from "./Dialog";

export const SHORTCUTS: readonly { keys: string; action: string }[] = [
  { keys: "Ctrl/Cmd + K", action: "Open the command palette" },
  { keys: "?", action: "Show this help" },
  { keys: "[", action: "Toggle the sidebar" },
  { keys: "g then o", action: "Go to Overview" },
  { keys: "g then r", action: "Go to Run Explorer" },
  { keys: "g then a", action: "Go to Approval Inbox" },
];

/** UI-31: lists every shortcut and lets the user turn the single-character ones off (WCAG 2.1.4). */
export function HelpDialog({ onClose, singleKeys, onSingleKeys }: { onClose: () => void; singleKeys: boolean; onSingleKeys: (v: boolean) => void }) {
  const titleId = useId();
  return (
    <Dialog titleId={titleId} onClose={onClose}>
      <h2 id={titleId} className="text-base font-semibold">
        Keyboard shortcuts
      </h2>
      <table className="mt-3 w-full text-left">
        <thead>
          <tr>
            <th scope="col" className="pb-1 font-semibold">Keys</th>
            <th scope="col" className="pb-1 font-semibold">Action</th>
          </tr>
        </thead>
        <tbody>
          {SHORTCUTS.map((s) => (
            <tr key={s.keys}>
              <td className="py-1 pr-4 font-mono">{s.keys}</td>
              <td className="py-1">{s.action}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-2 text-xs text-muted">Single-character shortcuts are inactive while you type in a text field.</p>
      <label className="mt-3 flex items-center gap-2">
        <input type="checkbox" checked={singleKeys} onChange={(e) => onSingleKeys(e.target.checked)} />
        <span>Enable single-character shortcuts</span>
      </label>
      <button type="button" onClick={onClose} className="mt-4 min-h-8 rounded-md border border-line px-3">
        Close
      </button>
    </Dialog>
  );
}
