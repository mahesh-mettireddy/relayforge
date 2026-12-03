import * as RadixTabs from "@radix-ui/react-tabs";
import type { ReactNode } from "react";

export interface TabItem {
  id: string;
  label: string;
  content: ReactNode;
}

/** Accessible tabs (Radix). Content of inactive tabs is not mounted. */
export function Tabs({ items, label, defaultId, value, onValueChange }: { items: readonly TabItem[]; label: string; defaultId?: string; value?: string; onValueChange?: (id: string) => void }) {
  const first = items[0]?.id;
  return (
    <RadixTabs.Root
      {...(value !== undefined ? { value } : { defaultValue: defaultId ?? first })}
      {...(onValueChange ? { onValueChange } : {})}
    >
      <RadixTabs.List aria-label={label} className="flex flex-wrap gap-1 border-b border-line">
        {items.map((t) => (
          <RadixTabs.Trigger
            key={t.id}
            value={t.id}
            className="min-h-8 rounded-t-md border border-transparent px-3 data-[state=active]:border-line data-[state=active]:bg-raised data-[state=active]:font-semibold"
          >
            {t.label}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {items.map((t) => (
        <RadixTabs.Content key={t.id} value={t.id} className="pt-4">
          {t.content}
        </RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
}
