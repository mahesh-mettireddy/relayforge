import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { readStoredPreference, resolveTheme, ThemeProvider, THEME_STORAGE_KEY, useTheme } from "./theme";

function Probe() {
  const { preference, resolved, setPreference } = useTheme();
  return (
    <div>
      <span data-testid="state">{`${preference}:${resolved}`}</span>
      <button onClick={() => setPreference("dark")}>dark</button>
    </div>
  );
}

describe("theme", () => {
  it("defaults to the system preference", () => {
    expect(readStoredPreference()).toBe("system");
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });

  it("ignores invalid stored values", () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, "neon");
    expect(readStoredPreference()).toBe("system");
  });

  it("stores only the theme preference and applies it to the document", async () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    await userEvent.click(screen.getByText("dark"));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.length).toBe(1);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(window.sessionStorage.length).toBe(0);
  });
});
