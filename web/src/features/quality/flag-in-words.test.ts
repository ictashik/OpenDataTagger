import { describe, expect, it } from "vitest";
import { flagInWords, roleInWords } from "./flag-in-words";

describe("flagInWords", () => {
  it("says what happened to an escalation that was given up", () => {
    expect(flagInWords("escalation failed: timed out")).toBe(
      "The escalation was given up (timed out). The cell holds the first answer; check it.",
    );
    expect(flagInWords("escalation failed: ")).toBe(
      "The escalation was given up. The cell holds the first answer; check it.",
    );
  });

  it("says how few answers a consensus got", () => {
    expect(flagInWords("only 2 of 3 answered")).toBe(
      "Only 2 of the 3 calls this column needs were answered. The winner was counted from them; check it.",
    );
  });

  it("says which answers disagreed, as the engine counted them", () => {
    expect(flagInWords("disagreement: yes 2, no 1")).toBe(
      "The answers disagreed: yes 2, no 1. Fewer agreed than the column asks for; check it.",
    );
  });

  it("says a checker found the answer wrong, and gives its reason", () => {
    expect(flagInWords("verify: the note says no")).toBe(
      "A checker said the answer is wrong: the note says no. Check it.",
    );
    expect(flagInWords("verify: ")).toBe("A checker said the answer is wrong. Check it.");
  });

  it("says no one checked an answer whose checker was given up", () => {
    expect(flagInWords("unverified: timed out")).toBe(
      "The checker was given up (timed out), so the answer went unchecked. Check it.",
    );
  });

  it("names the items a checker rejected, and those it never checked", () => {
    expect(flagInWords("verify: item 2: not a fruit; item 3")).toBe(
      "A checker rejected items of the list — item 2: not a fruit; item 3. Check them.",
    );
    expect(flagInWords("verify: item 1: too green; unverified: items 2 to 3: timed out")).toBe(
      "A checker rejected items of the list — item 1: too green. " +
        "The checker was given up on items 2 to 3 (timed out), so they went unchecked. Check them.",
    );
    expect(flagInWords("unverified: item 2: timed out")).toBe(
      "The checker was given up on item 2 (timed out), so it went unchecked. Check the list.",
    );
    // A reason about a whole answer that happens to start like a list's.
    expect(flagInWords("verify: item 1 is not mentioned")).toBe(
      "A checker said the answer is wrong: item 1 is not mentioned. Check it.",
    );
  });

  it("leaves a shape it does not know as it is", () => {
    expect(flagInWords("something else entirely")).toBe("something else entirely");
  });
});

describe("roleInWords", () => {
  it("says the four roles of a vote in words", () => {
    expect(roleInWords("answer")).toBe("the run's model's first answer");
    expect(roleInWords("escalation")).toBe("the escalation's answer");
    expect(roleInWords("voter")).toBe("a voter's answer");
    expect(roleInWords("verdict")).toBe("a checker's verdict");
  });

  it("leaves an unknown role as it is", () => {
    expect(roleInWords("oracle")).toBe("oracle");
  });
});