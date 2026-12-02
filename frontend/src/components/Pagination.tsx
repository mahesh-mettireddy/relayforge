/**
 * Cursor pagination controls. The API returns `next_cursor` only, so "previous" is a stack the caller keeps.
 * Page numbers and totals are never shown because the contract does not provide them.
 */
export function Pagination({
  hasPrevious,
  hasNext,
  onPrevious,
  onNext,
  busy = false,
}: {
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
  busy?: boolean;
}) {
  const cls = "min-h-8 rounded-md border border-line px-3 disabled:opacity-50";
  return (
    <nav aria-label="Pagination" className="mt-3 flex items-center gap-2">
      <button type="button" className={cls} disabled={!hasPrevious || busy} onClick={onPrevious}>
        Previous
      </button>
      <button type="button" className={cls} disabled={!hasNext || busy} onClick={onNext}>
        Next
      </button>
    </nav>
  );
}

/** Helper state for cursor stacks: `cursors[0]` is the first page (undefined cursor). */
export function nextCursorStack(stack: readonly (string | undefined)[], next: string): (string | undefined)[] {
  return [...stack, next];
}
