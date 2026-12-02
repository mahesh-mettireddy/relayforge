import * as Dialog from "@radix-ui/react-dialog";
import type { ReactNode } from "react";
import { useRestoreFocus } from "./useRestoreFocus";

/** Confirmation for consequential actions. The confirm button is never the default focus for destructive actions. */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  onConfirm,
  destructive = false,
  busy = false,
  confirmDisabled = false,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel: string;
  onConfirm: () => void;
  destructive?: boolean;
  busy?: boolean;
  /** Disables the confirm button without implying a request is in flight. */
  confirmDisabled?: boolean;
  children?: ReactNode;
}) {
  const focus = useRestoreFocus();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-30 bg-black/50" />
        <Dialog.Content {...focus} className="fixed top-1/4 left-1/2 z-40 w-full max-w-md -translate-x-1/2 rounded-md border border-line bg-surface p-4 text-fg shadow-lg">
          <Dialog.Title className="text-base font-semibold">{title}</Dialog.Title>
          <Dialog.Description className="mt-2 text-muted">{description}</Dialog.Description>
          {children ? <div className="mt-3">{children}</div> : null}
          <div className="mt-4 flex justify-end gap-2">
            <Dialog.Close className="min-h-8 rounded-md border border-line px-3" data-autofocus={destructive ? "" : undefined}>
              Cancel
            </Dialog.Close>
            <button
              type="button"
              disabled={busy || confirmDisabled}
              onClick={onConfirm}
              className={`min-h-8 rounded-md border px-3 disabled:opacity-50 ${destructive ? "border-danger text-danger" : "border-focus font-semibold"}`}
            >
              {confirmLabel}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
