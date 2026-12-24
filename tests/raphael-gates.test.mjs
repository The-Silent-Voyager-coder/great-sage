import assert from "node:assert/strict";
import test from "node:test";
import {
  buildRaphaelStatus,
  computeStabilityStreak,
  extractRecallTerms,
  recallMemories,
  validateNormalizedBoxes,
} from "../lib/raphael-gates.mjs";

test("vision bounds validator accepts in-frame boxes and computes pixel centers with multi-monitor offset", () => {
  const res = validateNormalizedBoxes(
    [{ id: "btn", label: "Collect", x: 0.25, y: 0.5, width: 0.5, height: 0.25, confidence: 0.92 }],
    { frameWidth: 1000, frameHeight: 800, originX: 1920, originY: 100 },
  );
  assert.equal(res.clamped, false);
  assert.equal(res.accepted.length, 1);
  assert.equal(res.dropped.length, 0);
  assert.equal(res.accepted[0].center_x, 0.5);
  assert.equal(res.accepted[0].center_y, 0.625);
  assert.equal(res.accepted[0].px_center_x, 1920 + 500);
  assert.equal(res.accepted[0].px_center_y, 100 + 500);
});

test("vision bounds validator drops out-of-frame boxes and NEVER clamps them", () => {
  const res = validateNormalizedBoxes([
    { label: "overflow_x", x: 0.8, y: 0.1, width: 0.3, height: 0.2 },
    { label: "overflow_y", x: 0.1, y: 0.9, width: 0.2, height: 0.2 },
    { label: "neg_x", x: -0.05, y: 0.1, width: 0.2, height: 0.2 },
    { label: "zero_w", x: 0.2, y: 0.2, width: 0, height: 0.2 },
    { label: "nan_val", x: "oops", y: 0.2, width: 0.2, height: 0.2 },
    { label: "valid", x: 0.1, y: 0.1, width: 0.2, height: 0.2 },
  ]);
  assert.equal(res.clamped, false);
  assert.deepEqual(res.accepted.map((b) => b.label), ["valid"]);
  assert.deepEqual(
    res.dropped.map((b) => b.reason),
    ["exceeds_frame_x", "exceeds_frame_y", "negative_origin", "non_positive_size", "invalid_number"],
  );
});

test("recall gating filters stopwords and low-coverage or low-confidence entries", () => {
  const terms = extractRecallTerms("What is the build machine for Great Sage?");
  assert.ok(terms.includes("build"));
  assert.ok(terms.includes("machine"));
  assert.ok(!terms.includes("what"));
  assert.ok(!terms.includes("the"));

  const nowMs = Date.parse("2026-12-21T00:00:00Z");
  const items = [
    {
      id: "strong",
      content: "Primary build machine runs RTX 4050 CUDA",
      source: "dashboard",
      provenance: "user_explicit",
      confidence: 0.9,
      created_at: "2026-12-21T00:00:00Z",
    },
    {
      id: "partial_low_conf",
      content: "Build machine old note",
      source: "dashboard",
      provenance: "user_explicit",
      confidence: 0.1,
      created_at: "2026-12-21T00:00:00Z",
    },
    {
      id: "noise",
      content: "Preferred coffee is espresso",
      source: "dashboard",
      provenance: "user_explicit",
      confidence: 0.95,
      created_at: "2026-12-21T00:00:00Z",
    },
  ];
  const out = recallMemories(items, "build machine cuda", { nowMs });
  assert.deepEqual(out.results.map((r) => r.item.id), ["strong"]);
  assert.equal(out.gated_out, 2);
  assert.equal(out.results[0].score, Number((0.5 * 1 + 0.3 * 0.9 + 0.2 * 1).toFixed(4)));
});

test("recall gating refuses stopword-only queries honestly", () => {
  const out = recallMemories([{ id: "1", content: "the a is", confidence: 0.9 }], "what is the");
  assert.equal(out.results.length, 0);
  assert.equal(out.reason, "query_only_stopwords");
});

test("stability streak counts consecutive green days in local timezone and stops at failure or gap", () => {
  const s1 = computeStabilityStreak([
    { at: "2026-12-19T10:00:00Z", ok: true },
    { at: "2026-12-20T10:00:00Z", ok: true },
  ], { timeZone: "UTC", targetDays: 30 });
  assert.equal(s1.streak_days, 2);
  assert.equal(s1.remaining_days, 28);
  assert.equal(s1.broken_on, null);

  const s2 = computeStabilityStreak([
    { at: "2026-12-18T10:00:00Z", ok: true },
    { at: "2026-12-19T10:00:00Z", ok: false },
    { at: "2026-12-20T10:00:00Z", ok: true },
  ], { timeZone: "UTC" });
  assert.equal(s2.streak_days, 1);
  assert.equal(s2.broken_on, "2026-12-19");

  const s3 = computeStabilityStreak([
    { at: "2026-12-17T10:00:00Z", ok: true },
    { at: "2026-12-20T10:00:00Z", ok: true },
  ], { timeZone: "UTC" });
  assert.equal(s3.streak_days, 1);
  assert.equal(s3.broken_on, null);
});

test("Raphael status never falsely marks promotion ready inside headless container", () => {
  const status = buildRaphaelStatus({ nimConfigured: true, toolsCount: 31, memoryCount: 4 });
  assert.equal(status.promotion_ready, false);
  assert.equal(status.stage, "Great Sage");
  assert.equal(status.target_stage, "Raphael");
  const eyes = status.gates.find((g) => g.id === "eyes");
  assert.equal(eyes.status, "partial");
});
