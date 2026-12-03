import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Link, useSearchParams } from "react-router";
import { PageHeader } from "../../components/PageHeader";
import { LoadingState, NotFoundState } from "../../components/PageState";
import { DOCS, loadDoc, searchDocs, type DocMeta } from "./catalog";

/** Raw HTML is never rendered (react-markdown skips it). Only http(s) links are active and images are dropped (UI-125). */
const components = {
  a: ({ href, children }: { href?: string | undefined; children?: React.ReactNode }) =>
    href && /^https?:\/\//i.test(href) ? (
      <a href={href} rel="noopener noreferrer" target="_blank" className="underline">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  img: () => null,
  h1: ({ children }: { children?: React.ReactNode }) => <h3>{children}</h3>,
  h2: ({ children }: { children?: React.ReactNode }) => <h3>{children}</h3>,
  h3: ({ children }: { children?: React.ReactNode }) => <h4>{children}</h4>,
  h4: ({ children }: { children?: React.ReactNode }) => <h5>{children}</h5>,
  h5: ({ children }: { children?: React.ReactNode }) => <h6>{children}</h6>,
  pre: ({ children }: { children?: React.ReactNode }) => (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- scrollable code block must be keyboard focusable
    <pre tabIndex={0} className="mono overflow-x-auto rounded-md border border-line bg-raised p-3 text-sm">
      {children}
    </pre>
  ),
  table: ({ children }: { children?: React.ReactNode }) => (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- scrollable table region must be keyboard focusable
    <div className="overflow-x-auto" role="region" aria-label="Table" tabIndex={0}>
      <table className="my-3 w-full text-left text-sm">{children}</table>
    </div>
  ),
  th: ({ children }: { children?: React.ReactNode }) => (
    <th scope="col" className="border-b border-line px-2 py-1">
      {children}
    </th>
  ),
  td: ({ children }: { children?: React.ReactNode }) => <td className="border-b border-line px-2 py-1 align-top">{children}</td>,
};

function Article({ doc }: { doc: DocMeta }) {
  const [state, setState] = useState<{ slug: string; text: string } | undefined>();
  useEffect(() => {
    let live = true;
    void loadDoc(doc.slug)?.then((text) => {
      if (live) setState({ slug: doc.slug, text });
    });
    return () => {
      live = false;
    };
  }, [doc.slug]);
  if (state?.slug !== doc.slug) return <LoadingState label="Loading article" />;
  return (
    <article aria-labelledby="doc-title" className="max-w-3xl [overflow-wrap:anywhere] space-y-3 [&_h3]:mt-6 [&_h3]:text-lg [&_h3]:font-semibold [&_h4]:mt-4 [&_h4]:font-semibold [&_li]:ml-5 [&_li]:list-disc [&_p]:my-2 [&_code]:mono">
      <h2 id="doc-title" className="text-xl font-semibold">
        {doc.title}
      </h2>
      <p className="text-sm text-muted">Source: {doc.sources.join(", ")}. This is a static extract. It does not describe tenant data.</p>
      <ReactMarkdown skipHtml components={components}>
        {state.text}
      </ReactMarkdown>
    </article>
  );
}

export default function DocsPage() {
  const [params] = useSearchParams();
  const slug = params.get("page") ?? DOCS[0]!.slug;
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<readonly DocMeta[]>(DOCS);

  useEffect(() => {
    let live = true;
    void searchDocs(query).then((r) => {
      if (live) setResults(r);
    });
    return () => {
      live = false;
    };
  }, [query]);

  const doc = DOCS.find((d) => d.slug === slug);
  const groups = [...new Set(results.map((d) => d.group))];

  return (
    <>
      <PageHeader
        title="Documentation"
        description="Static extracts of the approved project documents. Limitations are stated in text. Nothing here is a control."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Documentation" }]}
      />
      <div className="grid grid-cols-1 gap-6 md:grid-cols-[16rem_minmax(0,1fr)]">
        <nav aria-label="Documentation contents" className="min-w-0">
          <label htmlFor="docs-search" className="block text-sm font-medium">
            Search titles and headings
          </label>
          <input
            id="docs-search"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="mt-1 min-h-8 w-full rounded-md border border-line bg-surface px-2"
          />
          <p role="status" className="mt-1 text-sm text-muted">
            {results.length} {results.length === 1 ? "article" : "articles"} shown
          </p>
          {groups.map((g) => (
            <div key={g} className="mt-3">
              <h2 className="text-sm font-semibold text-muted">{g}</h2>
              <ul className="mt-1">
                {results
                  .filter((d) => d.group === g)
                  .map((d) => (
                    <li key={d.slug}>
                      <Link
                        to={`/docs?page=${d.slug}`}
                        {...(d.slug === slug ? { "aria-current": "page" as const } : {})}
                        className={`block min-h-6 rounded-md px-2 py-1 ${d.slug === slug ? "bg-raised font-semibold" : ""}`}
                      >
                        {d.title}
                      </Link>
                    </li>
                  ))}
              </ul>
            </div>
          ))}
        </nav>
        <div>{doc ? <Article doc={doc} /> : <NotFoundState backTo={<Link to="/docs">Back to documentation</Link>} backLabel="Back to documentation" />}</div>
      </div>
    </>
  );
}
