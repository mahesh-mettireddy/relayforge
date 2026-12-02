/** Static docs index. Every article is a verbatim extract of an approved document under /docs, bundled at build time. */
export interface DocMeta {
  slug: string;
  title: string;
  group: string;
  sources: readonly string[];
}

export const DOCS: readonly DocMeta[] = [
  { slug: "getting-started", title: "Getting started", group: "Start", sources: ["docs/README.md", "docs/DEPLOYMENT.md"] },
  { slug: "product-lifecycle", title: "Product lifecycle", group: "Start", sources: ["docs/PRD.md"] },
  { slug: "connector-onboarding", title: "Connector onboarding", group: "Build", sources: ["docs/FRD.md"] },
  { slug: "workflow-contracts", title: "Workflow contracts", group: "Build", sources: ["docs/FRD.md"] },
  { slug: "agent-context-architecture", title: "Agent and context architecture", group: "Architecture", sources: ["docs/CONTEXT_ENGINE.md"] },
  { slug: "security-approvals", title: "Security and approvals", group: "Architecture", sources: ["docs/SECURITY.md"] },
  { slug: "evaluation", title: "Evaluation and activation", group: "Operate", sources: ["docs/EVALUATION_SPEC.md"] },
  { slug: "recovery-operations", title: "Recovery and operational guidance", group: "Operate", sources: ["docs/DEPLOYMENT.md"] },
  { slug: "limitations", title: "Known limitations and non-goals", group: "Operate", sources: ["docs/PRD.md"] },
];

const modules = import.meta.glob("./content/*.md", { query: "?raw", import: "default" }) as Record<string, () => Promise<string>>;

export function loadDoc(slug: string): Promise<string> | undefined {
  if (!DOCS.some((d) => d.slug === slug)) return undefined;
  return modules[`./content/${slug}.md`]?.();
}

/** Client-side search over titles and the headings of the static articles. */
export async function searchDocs(query: string): Promise<DocMeta[]> {
  const q = query.trim().toLowerCase();
  if (!q) return [...DOCS];
  const hits: DocMeta[] = [];
  for (const d of DOCS) {
    if (d.title.toLowerCase().includes(q)) {
      hits.push(d);
      continue;
    }
    const text = (await loadDoc(d.slug)) ?? "";
    const headings = text.split("\n").filter((l) => /^#{1,6} /.test(l));
    if (headings.some((h) => h.toLowerCase().includes(q))) hits.push(d);
  }
  return hits;
}
