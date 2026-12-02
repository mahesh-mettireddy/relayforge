import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";
import { Drawer } from "./Drawer";
import { SCROLL_LOCK_CLASS, SCROLLBAR_GAP_VAR } from "./useScrollLock";

const locked = () => document.body.classList.contains(SCROLL_LOCK_CLASS);

function Both() {
  const [drawer, setDrawer] = useState(false);
  const [confirm, setConfirm] = useState(false);
  return (
    <>
      <button onClick={() => setDrawer(true)}>open drawer</button>
      <button onClick={() => setConfirm(true)}>open confirm</button>
      <Drawer open={drawer} onOpenChange={setDrawer} title="Drawer" description="d">
        <button onClick={() => setConfirm(true)}>nested confirm</button>
      </Drawer>
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} title="Confirm" description="c" confirmLabel="Go" onConfirm={() => {}} />
    </>
  );
}

afterEach(() => {
  Reflect.deleteProperty(document.documentElement, "clientWidth");
});

describe("body scroll lock without an inline style", () => {
  it("toggles a body class while a drawer is open and creates no <style> element", async () => {
    const user = userEvent.setup();
    const before = document.querySelectorAll("style").length;
    render(<Both />);
    expect(locked()).toBe(false);
    await user.click(screen.getByText("open drawer"));
    expect(await screen.findByRole("dialog", { name: "Drawer" })).toBeInTheDocument();
    expect(locked()).toBe(true);
    expect(document.querySelectorAll("style").length).toBe(before);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(locked()).toBe(false);
  });

  it("keeps the lock until the last of two nested modals closes", async () => {
    const user = userEvent.setup();
    render(<Both />);
    await user.click(screen.getByText("open drawer"));
    await user.click(await screen.findByText("nested confirm"));
    expect(await screen.findByRole("dialog", { name: "Confirm" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Confirm" })).not.toBeInTheDocument();
    expect(locked()).toBe(true);
    await user.keyboard("{Escape}");
    expect(locked()).toBe(false);
  });

  it("keeps focus containment, hidden background and focus restore", async () => {
    const user = userEvent.setup();
    render(<Both />);
    const opener = screen.getByText("open confirm");
    await user.click(opener);
    const dialog = await screen.findByRole("dialog", { name: "Confirm" });
    // Radix marks everything outside the dialog aria-hidden instead of setting aria-modal.
    expect(document.querySelector("[aria-hidden='true']")).not.toBeNull();
    expect(dialog.contains(document.activeElement)).toBe(true);
    await user.keyboard("{Escape}");
    expect(opener).toHaveFocus();
  });

  it("compensates for the vanished scrollbar and removes the compensation on close", async () => {
    const user = userEvent.setup();
    Object.defineProperty(document.documentElement, "clientWidth", { configurable: true, value: window.innerWidth - 15 });
    render(<Both />);
    await user.click(screen.getByText("open drawer"));
    await screen.findByRole("dialog", { name: "Drawer" });
    expect(document.body.style.getPropertyValue(SCROLLBAR_GAP_VAR)).toBe("15px");
    await user.keyboard("{Escape}");
    expect(document.body.style.getPropertyValue(SCROLLBAR_GAP_VAR)).toBe("");
  });

  it("blocks wheel and touch scrolling outside the open dialog, and only while it is open", async () => {
    const user = userEvent.setup();
    render(
      <>
        <div data-testid="behind">behind</div>
        <Both />
      </>,
    );
    const fire = (el: Element, type: "wheel" | "touchmove") => {
      const ev = new Event(type, { bubbles: true, cancelable: true });
      el.dispatchEvent(ev);
      return ev.defaultPrevented;
    };
    expect(fire(screen.getByTestId("behind"), "wheel")).toBe(false);
    await user.click(screen.getByText("open drawer"));
    const dialog = await screen.findByRole("dialog", { name: "Drawer" });
    expect(fire(screen.getByTestId("behind"), "wheel")).toBe(true);
    expect(fire(document.body, "touchmove")).toBe(true);
    expect(fire(dialog, "wheel")).toBe(false);
    // A nested modal is a separate portal. Scrolling inside it must not be blocked by the outer lock.
    await user.click(screen.getByText("nested confirm"));
    const confirm = await screen.findByRole("dialog", { name: "Confirm" });
    expect(fire(confirm, "wheel")).toBe(false);
    expect(fire(screen.getByTestId("behind"), "wheel")).toBe(true);
    await user.keyboard("{Escape}");
    await user.keyboard("{Escape}");
    expect(fire(screen.getByTestId("behind"), "wheel")).toBe(false);
  });
});
