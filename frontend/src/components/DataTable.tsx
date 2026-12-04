import { flexRender, getCoreRowModel, getSortedRowModel, useReactTable, type ColumnDef, type SortingState } from "@tanstack/react-table";
import { useState } from "react";
import { EmptyState } from "./PageState";

/**
 * Sortable table on TanStack Table. Sorting is client-side over the loaded page only, so the caption states it.
 * An empty list shows an EmptyState with a reason, never a blank table.
 */
export function DataTable<T>({
  columns,
  data,
  caption,
  getRowId,
  onRowActivate,
  rowClassName,
  emptyTitle = "Nothing to show",
  emptyReason,
}: {
  columns: ColumnDef<T, unknown>[];
  data: readonly T[];
  caption: string;
  getRowId?: (row: T) => string;
  onRowActivate?: (row: T) => void;
  /** Extra classes for a row, for example to highlight a discrepancy. Never the only cue: pair it with text. */
  rowClassName?: (row: T) => string | undefined;
  emptyTitle?: string;
  emptyReason?: string;
}) {
  const [sorting, setSorting] = useState<SortingState>([]);
  // eslint-disable-next-line react-hooks/incompatible-library -- TanStack Table is used as documented; the table instance is not passed to memoized children.
  const table = useReactTable({
    data: data as T[],
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    ...(getRowId ? { getRowId } : {}),
  });

  if (data.length === 0) return <EmptyState title={emptyTitle} {...(emptyReason ? { reason: emptyReason } : {})} />;

  return (
    <div className="console-table overflow-x-auto rounded-md border border-line bg-surface">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-raised">
          {table.getHeaderGroups().map((hg) => (
            <tr key={hg.id}>
              {hg.headers.map((h) => {
                const dir = h.column.getIsSorted();
                return (
                  <th
                    key={h.id}
                    scope="col"
                    className="px-4 py-3 text-xs font-semibold text-muted"
                    aria-sort={dir === "asc" ? "ascending" : dir === "desc" ? "descending" : h.column.getCanSort() ? "none" : undefined}
                  >
                    {h.isPlaceholder ? null : h.column.getCanSort() ? (
                      <button type="button" onClick={h.column.getToggleSortingHandler()} className="inline-flex items-center gap-1">
                        {flexRender(h.column.columnDef.header, h.getContext())}
                        <span aria-hidden="true">{dir === "asc" ? "▲" : dir === "desc" ? "▼" : ""}</span>
                      </button>
                    ) : (
                      flexRender(h.column.columnDef.header, h.getContext())
                    )}
                  </th>
                );
              })}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map((row) => (
            <tr
              key={row.id}
              className={`border-t border-line ${onRowActivate ? "cursor-pointer hover:bg-raised" : ""} ${rowClassName?.(row.original) ?? ""}`}
              {...(onRowActivate ? { onClick: () => onRowActivate(row.original) } : {})}
            >
              {row.getVisibleCells().map((c) => (
                <td key={c.id} className="px-4 py-2.5 align-top">
                  {flexRender(c.column.columnDef.cell, c.getContext())}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
