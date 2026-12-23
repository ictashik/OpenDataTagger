import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import beforePaint from "../../public/theme.js?raw";
import { ThemeSwitch } from "./ThemeSwitch";

const applied = () => document.documentElement.dataset.theme;
const pressed = (name: string) => screen.getByRole("button", { name, pressed: true });

describe("theme", () => {
  it("follows the system until the user chooses, and can go back", async () => {
    const user = userEvent.setup();
    render(<ThemeSwitch />);
    expect(pressed("System theme")).toBeInTheDocument();
    expect(applied()).toBeUndefined();

    await user.click(screen.getByRole("button", { name: "Dark theme" }));
    expect(applied()).toBe("dark");
    expect(pressed("Dark theme")).toBeInTheDocument();

    // What the next page load does before React starts.
    delete document.documentElement.dataset.theme;
    new Function(beforePaint)();
    expect(applied()).toBe("dark");

    await user.click(screen.getByRole("button", { name: "System theme" }));
    expect(applied()).toBeUndefined();
    new Function(beforePaint)();
    expect(applied()).toBeUndefined();
  });
});
