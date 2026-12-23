import { describe, expect, it } from "vitest";
import { ASPECT_PRESETS, STYLE_PRESETS } from "./presets";
import { draftFrom, errorsOf, extraFrom, presetOf, withPreset } from "./settings";
import { imageUrl, isImageSpec } from "./spec";

describe("the value of an image cell", () => {
  it("names a picture only when it is a picture's file", () => {
    expect(imageUrl("files/p1/images/abc-123.png")).toBe("/api/images/abc-123/file");
    expect(imageUrl("files/p1/images/abc.jpg")).toBe("/api/images/abc/file");
    for (const other of [null, "", "a cat", "files/p1/images/../x.png", "https://x/y.png"])
      expect(imageUrl(other)).toBeNull();
  });

  it("is made by a column the server calls an image column", () => {
    expect(isImageSpec({ extra: { image: {} } })).toBe(true);
    expect(isImageSpec({ extra: { ImageParams: '{"model": "m"}' } })).toBe(true);
    expect(isImageSpec({ extra: { ImageParams: "" } })).toBe(false);
    expect(isImageSpec({ extra: {} })).toBe(false);
  });
});

describe("image settings", () => {
  it("copies v1's size and style presets", () => {
    expect(ASPECT_PRESETS.map((p) => `${p.width}×${p.height}`)).toEqual([
      "512×512",
      "512×768",
      "768×512",
      "576×1024",
      "1024×576",
      "1344×768",
    ]);
    expect(STYLE_PRESETS.map((p) => p.name)).toEqual([
      "None",
      "Photorealistic",
      "Anime / Illustration",
      "Watercolor Painting",
      "Product Photography",
      "Cinematic",
    ]);
  });

  it("reads what the v1 import stored, and saves it under one key", () => {
    const old = {
      ImageParams: JSON.stringify({
        model: "tiny-sd",
        width: 768,
        seed: -1,
        lora: "ink",
        lora_scale: 0.8,
      }),
      ImageNaming: "title",
      ImageFormat: "JPEG",
      note: "kept",
    };
    const draft = draftFrom(old);
    expect(draft).toMatchObject({
      enabled: true,
      model: "tiny-sd",
      width: "768",
      height: "512",
      seed: "",
      loras: [{ id: "ink", scale: "0.8" }],
      nameFrom: "title",
      format: "jpg",
    });
    expect(extraFrom(old, draft)).toEqual({
      note: "kept",
      image: {
        model: "tiny-sd",
        negative_prompt: "",
        width: 768,
        height: 512,
        steps: 30,
        guidance: 7.5,
        seed: null,
        num_images: 1,
        loras: [{ id: "ink", scale: 0.8 }],
        scheduler: "default",
        name_from: "title",
        format: "jpg",
      },
    });
  });

  it("drops quality and lookups, which an image column cannot have, and keeps make-and-check", () => {
    const extra = {
      quality: { verify: {} },
      retrieval: { top_k: 3 },
      RetrievalConfig: '{"enabled": true}',
      image: { model: "m", check: { retries: 2 } },
    };
    const next = extraFrom(extra, draftFrom(extra));
    expect(Object.keys(next)).toEqual(["image"]);
    expect(next["image"]).toMatchObject({ model: "m", check: { retries: 2 } });
  });

  it("takes the whole setting out when the column stops making images", () => {
    const extra = { image: { model: "m" }, quality: undefined, note: 1 };
    expect(extraFrom(extra, { ...draftFrom(extra), enabled: false })).toEqual({
      quality: undefined,
      note: 1,
    });
    expect(draftFrom({}).enabled).toBe(false);
  });

  it("refuses what the server would", () => {
    const good = draftFrom({ image: { model: "m", seed: 0 } });
    expect(errorsOf(good)).toEqual({});
    expect(
      Object.keys(
        errorsOf({
          ...good,
          model: " ",
          width: "63",
          height: "512.5",
          steps: "0",
          guidance: "101",
          seed: "-1",
          numImages: "17",
          loras: [{ id: "ink", scale: "11" }],
        }),
      ),
    ).toEqual(["model", "width", "height", "steps", "guidance", "seed", "numImages", "loras"]);
  });

  it("applies a style preset, and takes only a preset's text out again", () => {
    const draft = draftFrom({ image: { model: "m", negative_prompt: "my own words" } });
    expect(presetOf(draft)).toBeUndefined();
    const cinematic = withPreset(draft, "Cinematic");
    expect(cinematic).toMatchObject({ steps: "32", guidance: "7.5" });
    expect(presetOf(cinematic)?.name).toBe("Cinematic");
    expect(withPreset(cinematic, "None")).toMatchObject({ negativePrompt: "", steps: "32" });
    expect(withPreset(draft, "None").negativePrompt).toBe("my own words");
  });
});
