import { describe, expect, it } from "vitest";
import css from "./tokens.css?raw";

const blocks = [...css.matchAll(/(:root[^{]*)\{([^}]*)\}/g)].map(([, selector, body]) => ({
  selector: selector.trim(),
  tokens: Object.fromEntries(
    [...body.matchAll(/--([\w-]+):\s*(#[0-9a-f]{6});/g)].map(([, name, value]) => [name, value]),
  ),
}));
const [light, systemDark, chosenDark] = blocks;

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((start) => {
    const channel = parseInt(hex.slice(start, start + 2), 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

describe("design tokens", () => {
  it("matches DESIGN §13", () => {
    const names = ["bg", "panel", "line", "ink", "muted", "accent", "working", "attention", "failed"];
    expect(names.map((name) => light.tokens[name])).toEqual(
      "#f5f7f5 #ffffff #dbe1dc #131a16 #57635c #0b7350 #8a6d00 #9a5300 #b42318".split(" "),
    );
    expect(names.map((name) => chosenDark.tokens[name])).toEqual(
      "#0a0c0b #121514 #242a27 #e8eeea #7f8b85 #3ecf8e #ffd60a #ff9a00 #ff4d42".split(" "),
    );
  });

  it("uses one dark palette whether the system or the user asks for it", () => {
    expect(blocks).toHaveLength(3);
    expect(systemDark.tokens).toEqual(chosenDark.tokens);
    expect(Object.keys(chosenDark.tokens)).toEqual(Object.keys(light.tokens));
  });

  it.each([
    ["light", light],
    ["dark", chosenDark],
  ])("keeps %s text at WCAG AA contrast", (_name, { tokens }) => {
    const pairs = [
      ...["ink", "muted", "accent", "working", "attention", "failed"].flatMap((text) => [
        [text, "bg"],
        [text, "panel"],
      ]),
      ...["accent", "working", "attention", "failed"].flatMap((tone) => [
        [tone, `${tone}-soft`],
        ["ink", `${tone}-soft`],
      ]),
      ["on-accent", "accent"],
    ];
    const tooLow = pairs
      .map(([text, back]) => ({ text, back, ratio: contrast(tokens[text], tokens[back]) }))
      .filter(({ ratio }) => !(ratio >= 4.5));
    expect(tooLow).toEqual([]);
  });
});
