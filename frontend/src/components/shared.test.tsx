import { type ColumnDef } from "@tanstack/react-table";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { Breadcrumbs } from "./Breadcrumbs";
import { ConfirmDialog } from "./ConfirmDialog";
import { DataTable } from "./DataTable";
import { Drawer } from "./Drawer";
import { KeyValue } from "./KeyValue";
import { PageHeader } from "./PageHeader";
import { Pagination } from "./Pagination";
import { Skeleton } from "./Skeleton";
import { Tabs } from "./Tabs";
import { UnavailableState } from "./UnavailableState";

interface Row {
  id: string;
  name: string;
}
const columns: ColumnDef<Row, unknown>[] = [
  { accessorKey: "name", header: "Name" },
  { accessorKey: "id", header: "ID", enableSorting: false },
];

describe("DataTable", () => {
  it("renders rows, sorts by a header and activates a row", async () => {
    const user = userEvent.setup();
    const onRow = vi.fn();
    render(
      <DataTable columns={columns} data={[{ id: "1", name: "b" }, { id: "2", name: "a" }]} caption="Things" onRowActivate={onRow} getRowId={(r) => r.id} />,
    );
    expect(screen.getByRole("table", { name: "Things" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Name/ }));
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]!).getByText("a")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute("aria-sort", "ascending");
    await user.click(rows[0]!);
    expect(onRow).toHaveBeenCalledWith({ id: "2", name: "a" });
  });

  it("shows an empty state with a reason instead of a blank table", () => {
    render(<DataTable columns={columns} data={[]} caption="Things" emptyTitle="No things" emptyReason="None match." />);
    expect(screen.getByRole("status")).toHaveTextContent("No things");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("page chrome", () => {
  it("PageHeader renders one h1 with breadcrumbs and actions", () => {
    render(
      <MemoryRouter>
        <PageHeader title="Runs" description="All runs" breadcrumbs={[{ label: "Home", to: "/" }, { label: "Runs" }]} actions={<button>Act</button>} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Runs" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Home" })).toHaveAttribute("href", "/");
    expect(screen.getByText("Runs", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Act" })).toBeInTheDocument();
  });

  it("Breadcrumbs marks the last crumb as current", () => {
    render(
      <MemoryRouter>
        <Breadcrumbs items={[{ label: "A", to: "/a" }, { label: "B" }]} />
      </MemoryRouter>,
    );
    expect(screen.getByText("B").closest("li")).toHaveAttribute("aria-current", "page");
  });
});

describe("KeyValue, Skeleton, UnavailableState", () => {
  it("KeyValue shows UNKNOWN for a missing value", () => {
    render(<KeyValue items={[{ label: "Cost", value: undefined }, { label: "Name", value: "x" }, { label: "Empty", value: "" }]} />);
    expect(screen.getAllByText("UNKNOWN")).toHaveLength(2);
    expect(screen.getByText("x")).toBeInTheDocument();
  });

  it("Skeleton is hidden from assistive technology", () => {
    const { container } = render(<Skeleton />);
    expect(container.firstChild).toHaveAttribute("aria-hidden", "true");
  });

  it("UnavailableState says UNAVAILABLE, names the endpoint and offers retry", async () => {
    const onRetry = vi.fn();
    render(<UnavailableState endpoint="GET /v1/policies" error={{ status: 404, kind: "not_found", requestId: "r-1" }} onRetry={onRetry} />);
    expect(screen.getByTestId("unavailable")).toHaveTextContent("UNAVAILABLE");
    expect(screen.getByText("GET /v1/policies")).toBeInTheDocument();
    expect(screen.getByText("r-1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalled();
  });
});

describe("Pagination", () => {
  it("disables controls at the ends and while busy", async () => {
    const next = vi.fn();
    const { rerender } = render(<Pagination hasPrevious={false} hasNext onPrevious={() => {}} onNext={next} />);
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(next).toHaveBeenCalled();
    rerender(<Pagination hasPrevious hasNext onPrevious={() => {}} onNext={next} busy />);
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });
});

describe("Tabs", () => {
  it("switches panels", async () => {
    render(<Tabs label="Sections" items={[{ id: "a", label: "A", content: <p>panel a</p> }, { id: "b", label: "B", content: <p>panel b</p> }]} />);
    expect(screen.getByRole("tablist", { name: "Sections" })).toBeInTheDocument();
    expect(screen.getByText("panel a")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "B" }));
    expect(screen.getByText("panel b")).toBeInTheDocument();
    expect(screen.queryByText("panel a")).not.toBeInTheDocument();
  });
});

describe("ConfirmDialog and Drawer", () => {
  function Confirm({ onConfirm }: { onConfirm: () => void }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>open</button>
        <ConfirmDialog open={open} onOpenChange={setOpen} title="Cancel run" description="This stops the run." confirmLabel="Cancel run" destructive onConfirm={onConfirm} />
      </>
    );
  }
  it("is labelled, confirms, and closes with Escape returning focus", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<Confirm onConfirm={onConfirm} />);
    const opener = screen.getByText("open");
    await user.click(opener);
    expect(await screen.findByRole("dialog", { name: "Cancel run" })).toHaveAccessibleDescription("This stops the run.");
    await user.click(screen.getByRole("button", { name: "Cancel run" }));
    expect(onConfirm).toHaveBeenCalled();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it("Drawer renders a labelled modal and closes with its button", async () => {
    const user = userEvent.setup();
    function D() {
      const [open, setOpen] = useState(true);
      return (
        <Drawer open={open} onOpenChange={setOpen} title="Approval" description="Review the request.">
          <p>body</p>
        </Drawer>
      );
    }
    render(<D />);
    expect(await screen.findByRole("dialog", { name: "Approval" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
