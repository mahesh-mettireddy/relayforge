import type { ReactNode } from "react";

export interface KeyValueItem {
  label: string;
  /** `undefined` renders as UNKNOWN. Never substitute a made-up value. */
  value: ReactNode | undefined;
  mono?: boolean;
}

/** Definition list for resource details. A missing value is shown as UNKNOWN. */
export function KeyValue({ items, className = "" }: { items: readonly KeyValueItem[]; className?: string }) {
  return (
    <dl className={`grid grid-cols-[minmax(8rem,max-content)_1fr] gap-x-4 gap-y-2 text-sm ${className}`}>
      {items.map((i) => (
        <div key={i.label} className="contents">
          <dt className="text-muted">{i.label}</dt>
          <dd className={i.mono ? "mono break-all" : "break-words"}>
            {i.value === undefined || i.value === null || i.value === "" ? <span className="text-muted">UNKNOWN</span> : i.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
