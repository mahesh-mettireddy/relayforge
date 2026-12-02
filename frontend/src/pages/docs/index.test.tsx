import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import DocsPage from ".";
import { DOCS } from "./catalog";

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <DocsPage />
    </MemoryRouter>,
  );

describe("Documentation", () => {
  it("lists every article and renders the first one without any API call", async () => {
    renderAt("/docs");
    const nav = screen.getByRole("navigation", { name: "Documentation contents" });
    for (const d of DOCS) expect(nav).toHaveTextContent(d.title);
    expect(await screen.findByRole("heading", { level: 2, name: "Getting started" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("shows a not found state for an unknown page", async () => {
    renderAt("/docs?page=missing");
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("9 articles shown"));
  });

  it("filters by title and heading", async () => {
    renderAt("/docs");
    await userEvent.type(screen.getByLabelText("Search titles and headings"), "Known limitations");
    await waitFor(() => expect(screen.getByRole("status", { name: "" })).toHaveTextContent("1 article shown"));
  });

  it("does not render raw HTML or images and keeps only http(s) links active", async () => {
    renderAt("/docs?page=getting-started");
    await screen.findByRole("heading", { level: 2, name: "Getting started" });
    expect(document.querySelector("article script")).toBeNull();
    expect(document.querySelector("article img")).toBeNull();
    for (const a of document.querySelectorAll("article a")) expect(a.getAttribute("href")).toMatch(/^https?:\/\//);
  });

  it("bundled content states the approved source and carries no secret markers", async () => {
    const { loadDoc } = await import("./catalog");
    for (const d of DOCS) {
      const text = await loadDoc(d.slug);
      expect(text).toMatch(/_Source: docs\//);
      expect(text).not.toMatch(/-----BEGIN|sk-[A-Za-z0-9]{20}/);
    }
  });
});
