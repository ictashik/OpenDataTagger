import { describe, expect, it } from "vitest";
import type { components } from "@/api/client";
import {
  buildQuality,
  draftOf,
  maxCallsOf,
  same,
  tagsOf,
  unrecognized,
  warningsOf,
  type QualityDraft,
} from "./quality";

type Spec = components["schemas"]["ColumnSpec"];

const spec = (over: Partial<Spec> = {}): Spec => ({
  name: "kind",
  prompt: "Say kind",
  type: "text",
  options: [],
  minimum: null,
  maximum: null,
  json_schema: null,
  context: null,
  condition: null,
  explain: true,
  think: "off",
  max_tokens: null,
  temperature: 0,
  extra: {},
  ...over,
});

const cascade: QualityDraft = {
  mode: "cascade",
  to: "big, small",
  values: [],
  notSure: false,
  voters: "",
  minAgree: "",
  by: "",
  checkThink: "low",
  checkTokens: "",
  items: false,
};

describe("tagsOf", () => {
  it("splits, trims and drops repeats", () => {
    expect(tagsOf("a, b ,,a ,")).toEqual(["a", "b"]);
    expect(tagsOf("")).toEqual([]);
  });
});

describe("draftOf and buildQuality", () => {
  it("reads no mode from what is not there", () => {
    expect(draftOf({}).mode).toBe("none");
    expect(draftOf({ quality: {} }).mode).toBe("none");
    expect(buildQuality({ ...cascade, mode: "none" })).toBeNull();
  });

  it("round-trips a cascade", () => {
    const quality = { cascade: { to: ["big", "small"], values: ["no"], not_sure: true } };
    const draft = draftOf({ quality });
    expect(draft.mode).toBe("cascade");
    expect(draft.to).toBe("big, small");
    expect(draft.values).toEqual(["no"]);
    expect(draft.notSure).toBe(true);
    expect(buildQuality(draft)).toEqual(quality);
  });

  it("round-trips a consensus", () => {
    const quality = { consensus: { voters: ["big", "same"], min_agree: 2 } };
    const draft = draftOf({ quality });
    expect(draft.mode).toBe("consensus");
    expect(draft.voters).toBe("big, same");
    expect(draft.minAgree).toBe("2");
    expect(buildQuality(draft)).toEqual(quality);
  });

  it("defaults how many must agree to all of them", () => {
    const draft: QualityDraft = { ...cascade, mode: "consensus", voters: "big, same" };
    expect(buildQuality(draft)).toEqual({ consensus: { voters: ["big", "same"], min_agree: 3 } });
  });

  it("round-trips a verify", () => {
    const quality = { verify: { by: ["checker"] } };
    expect(buildQuality(draftOf({ quality }))).toEqual(quality);
  });

  it("round-trips the checker's own thinking and token limit, leaving the defaults unsaid", () => {
    const quality = { verify: { by: ["checker"], think: "off", max_tokens: 2048 } };
    const draft = draftOf({ quality });
    expect([draft.checkThink, draft.checkTokens]).toEqual(["off", "2048"]);
    expect(buildQuality(draft)).toEqual(quality);
    expect(draftOf({ quality: { verify: { by: ["a"] } } }).checkThink).toBe("low");
    expect(buildQuality(draftOf({ quality: { verify: { by: ["a"], think: "low" } } }))).toEqual({
      verify: { by: ["a"] },
    });
    // A limit that is no number is left to the server to refuse.
    expect(buildQuality({ ...draft, checkTokens: "many" })).toEqual({
      verify: { by: ["checker"], think: "off", max_tokens: "many" },
    });
  });

  it("round-trips a verify of each item, and leaves the key out when off", () => {
    const quality = { verify: { by: ["checker"], items: true } };
    const draft = draftOf({ quality });
    expect(draft.items).toBe(true);
    expect(buildQuality(draft)).toEqual(quality);
    expect(buildQuality({ ...draft, items: false })).toEqual({ verify: { by: ["checker"] } });
    expect(same(draft, { ...draft, items: false })).toBe(false);
  });

  it("reads an unknown shape as no mode, and knows it is unknown", () => {
    expect(draftOf({ quality: { ensemble: {} } }).mode).toBe("none");
    expect(unrecognized({ quality: { ensemble: {} } })).toBe(true);
    expect(unrecognized({ quality: { verify: { by: ["a"] } } })).toBe(false);
    expect(unrecognized({ note: "kept" })).toBe(false);
  });
});

describe("maxCallsOf", () => {
  it("counts the calls of each mode", () => {
    expect(maxCallsOf({ ...cascade, mode: "none" })).toBe(1);
    expect(maxCallsOf(cascade)).toBe(2);
    expect(maxCallsOf({ ...cascade, mode: "verify" })).toBe(2);
    expect(maxCallsOf({ ...cascade, mode: "consensus", voters: "a, b" })).toBe(3);
  });
});

describe("same", () => {
  it("ignores how the tags are typed", () => {
    expect(same(cascade, { ...cascade, to: "big,,small" })).toBe(true);
    expect(same(cascade, { ...cascade, to: "big" })).toBe(false);
    expect(same(cascade, { ...cascade, notSure: true })).toBe(false);
  });
});

describe("warningsOf", () => {
  it("warns that consensus cannot count a text column", () => {
    expect(warningsOf({ ...cascade, mode: "consensus" }, spec())).toEqual([
      "Consensus counts answers, and this column's answers cannot be counted.",
      "Consensus needs at least one voter.",
    ]);
  });

  it("counts a number, a category and a json list of strings", () => {
    const voters = { ...cascade, mode: "consensus" as const, voters: "a" };
    expect(warningsOf(voters, spec({ type: "number" }))).toEqual([]);
    expect(warningsOf(voters, spec({ type: "category", options: ["a"] }))).toEqual([]);
    expect(
      warningsOf(voters, spec({ type: "json", json_schema: { type: "array", items: { type: "string" } } })),
    ).toEqual([]);
    expect(warningsOf(voters, spec({ type: "json", json_schema: { type: "object" } }))).toHaveLength(1);
  });

  it("warns that only a list has items to check", () => {
    const items = { ...cascade, mode: "verify" as const, by: "a", items: true };
    const list = spec({ type: "json", json_schema: { type: "array" } });
    expect(warningsOf(items, list)).toEqual([]);
    expect(warningsOf(items, spec({ type: "text" }))).toEqual([
      "Only a list answer (a json schema of type array) has items to check.",
    ]);
  });

  it("warns for an empty mode, and for values on other types", () => {
    expect(warningsOf({ ...cascade, to: "" }, spec())).toEqual([
      "Cascade needs at least one model to escalate to.",
    ]);
    expect(warningsOf({ ...cascade, values: ["a"] }, spec())).toEqual([
      "Only bool and category columns have first answers to hand on.",
    ]);
    expect(warningsOf({ ...cascade, mode: "verify" }, spec())).toEqual([
      "Verify needs at least one model to check the answer.",
    ]);
  });

  it("warns when the checker's token limit is no limit", () => {
    const verify = { ...cascade, mode: "verify" as const, by: "a" };
    expect(warningsOf({ ...verify, checkTokens: "512" }, spec())).toEqual([]);
    for (const checkTokens of ["0", "1.5", "many", "200001"]) {
      expect(warningsOf({ ...verify, checkTokens }, spec())).toEqual([
        "The checker's token limit is a whole number from 1 to 200000.",
      ]);
    }
  });

  it("warns when how many must agree is out of range", () => {
    const consensus = { ...cascade, mode: "consensus" as const, voters: "a" };
    expect(warningsOf({ ...consensus, minAgree: "2" }, spec({ type: "bool" }))).toEqual([]);
    expect(warningsOf({ ...consensus, minAgree: "3" }, spec({ type: "bool" }))).toEqual([
      "How many must agree is a whole number from 1 to 2.",
    ]);
  });

  it("warns about quality on an image column, and only when there is quality", () => {
    const image = spec({ extra: { image: {} } });
    expect(warningsOf({ ...cascade, mode: "none" }, image)).toEqual([]);
    expect(warningsOf(cascade, image)).toEqual([
      "An image column has no quality settings; the server refuses them.",
    ]);
  });
});