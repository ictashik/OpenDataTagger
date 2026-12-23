import { describe, expect, it } from "vitest";
import { image, imageCell } from "@/features/images/testing";
import { approvalOf, faceOf, stateOf } from "./state";

const two = [image("first"), image("second")];
const chosen = imageCell(1, {
  images: two,
  shown: "second",
  review: { action: "edit", value: two[1].file },
});

describe("approving a picture", () => {
  it("accepts only a cell nobody reviewed, about the picture it holds", () => {
    const fresh = imageCell(1, { images: two, shown: "first" });
    expect(approvalOf(fresh, two[0])).toEqual({ action: "accept" });
    // Another candidate is chosen by its file, which is approval too.
    expect(approvalOf(fresh, two[1])).toEqual({ action: "edit", value: two[1].file });
  });

  it("never sends an accept after a choice: §5 would put the first picture back", () => {
    expect(approvalOf(chosen, two[1])).toBeNull();
    expect(approvalOf(chosen, two[0])).toEqual({ action: "edit", value: two[0].file });
    const accepted = imageCell(1, { images: two, review: { action: "accept", value: null } });
    expect(approvalOf(accepted, two[0])).toBeNull();
  });

  it("approves a rejected cell by naming the picture on screen", () => {
    const rejected = imageCell(1, {
      images: two,
      shown: null,
      review: { action: "reject", value: null },
    });
    expect(faceOf(rejected)?.id).toBe("second");
    expect(approvalOf(rejected, faceOf(rejected))).toEqual({
      action: "edit",
      value: two[1].file,
    });
  });

  it("offers nothing while a picture is being made", () => {
    const queued = imageCell(1, { status: "pending", shown: null });
    expect(approvalOf(queued, faceOf(queued))).toBeNull();
    expect(stateOf(queued).word).toBe("queued");
  });

  it("shows no old picture on a failed card, so none can be approved unseen", () => {
    const failed = imageCell(1, {
      status: "failed",
      shown: null,
      images: [image("old", { current: false })],
    });
    expect(faceOf(failed)).toBeUndefined();
    expect(approvalOf(failed, faceOf(failed))).toBeNull();
    // Looked at large, it can be chosen.
    expect(approvalOf(failed, failed.images[0])).toEqual({
      action: "edit",
      value: failed.images[0].file,
    });
  });
});
