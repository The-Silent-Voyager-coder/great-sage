import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  buildIngestionPreview,
  chunkTextDeterministic,
  hasBinaryBytes,
  isProtectedPath,
  MAX_TOTAL_FRAMES,
  prepareChatAttachments,
  prepareChatMedia,
  scanAllowedDirectory,
  scanAndRedactSecrets,
} from "../lib/doc-ingest.mjs";
import { recallMemories } from "../lib/raphael-gates.mjs";

test("chunkTextDeterministic packs lines deterministically and splits oversized lines on whitespace", () => {
  const sample = "alpha beta gamma\ndelta epsilon\n" + "word ".repeat(80);
  const a = chunkTextDeterministic(sample, 200);
  const b = chunkTextDeterministic(sample, 200);
  assert.deepEqual(a, b);
  assert.ok(a.length >= 2);
  for (const chunk of a) {
    assert.ok(chunk.length <= 200, `chunk exceeded 200 chars: ${chunk.length}`);
  }
});

test("protected paths, vendor directories, and binary bytes are rejected", () => {
  assert.equal(isProtectedPath(".env"), true);
  assert.equal(isProtectedPath("config/.env.production"), true);
  assert.equal(isProtectedPath("keys/server.pem"), true);
  assert.equal(isProtectedPath("node_modules/pkg/index.js"), true);
  assert.equal(isProtectedPath("data/sage-memory.db"), true);
  assert.equal(isProtectedPath("../etc/passwd"), true);
  assert.equal(isProtectedPath("docs/MEMORY.md"), false);
  assert.equal(hasBinaryBytes(Buffer.from([65, 0, 66])), true);
  assert.equal(hasBinaryBytes("hello\u0000world"), true);
  assert.equal(hasBinaryBytes("plain markdown text"), false);
});

test("secret scanner redacts keys and tokens without destroying surrounding text", () => {
  const input = "endpoint: https://example.com\napi_key=sk-1234567890abcdef1234\nAuthorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdef";
  const res = scanAndRedactSecrets(input, { redact: true });
  assert.ok(res.hits >= 2);
  assert.equal(res.text.includes("sk-1234567890abcdef1234"), false);
  assert.equal(res.text.includes("eyJhbGciOiJIUzI1NiJ9"), false);
  assert.equal(res.text.includes("[REDACTED]"), true);
});

test("buildIngestionPreview enforces hash idempotence, replace soft-delete targets, and skip counts", () => {
  const first = buildIngestionPreview({
    files: [
      { name: "guide.md", content: "Caching avoids repeated expensive work across requests." },
      { name: ".env", content: "API_KEY=secret123456" },
      { name: "image.png", content: "not really an image" },
      { name: "empty.txt", content: "   " },
    ],
    existingMemories: [],
    chunkChars: 200,
    maxChunks: 10,
  });
  assert.equal(first.files_scanned, 1);
  assert.equal(first.new_chunks, 1);
  assert.equal(first.skip_reasons.protected, 1);
  assert.equal(first.skip_reasons.unsupported, 1);
  assert.equal(first.skip_reasons.empty, 1);

  const existing = first.chunks.map((c, idx) => ({
    id: `mem_existing_${idx}`,
    type: "semantic",
    provenance: "document",
    source: c.source,
    content: c.content,
    confidence: c.confidence,
    deleted: false,
    created_at: new Date().toISOString(),
    metadata: { content_hash: c.content_hash },
  }));

  const dup = buildIngestionPreview({
    files: [{ name: "guide.md", content: "Caching avoids repeated expensive work across requests." }],
    existingMemories: existing,
    replace: false,
  });
  assert.equal(dup.new_chunks, 0);
  assert.equal(dup.skipped_unchanged, 1);

  const rep = buildIngestionPreview({
    files: [{ name: "guide.md", content: "Caching avoids repeated expensive work across requests." }],
    existingMemories: existing,
    replace: true,
  });
  assert.equal(rep.new_chunks, 1);
  assert.equal(rep.replaced_chunks, 1);
  assert.deepEqual(rep.replace_ids, ["mem_existing_0"]);

  // Verify recall gating finds ingested semantic document chunks
  const recalled = recallMemories(existing, "caching repeated work");
  assert.equal(recalled.results.length, 1);
  assert.ok(recalled.results[0].score > 0.5);
});

test("scanAllowedDirectory blocks path escapes and skips vendor/protected/binary files", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "gs-ingest-"));
  try {
    fs.writeFileSync(path.join(tmp, "note.md"), "Valid note content for scanning.");
    fs.writeFileSync(path.join(tmp, ".env"), "TOKEN=abcdef123456");
    fs.writeFileSync(path.join(tmp, "bin.txt"), Buffer.from([1, 2, 0, 3]));
    fs.mkdirSync(path.join(tmp, "node_modules"));
    fs.writeFileSync(path.join(tmp, "node_modules", "ignored.js"), "console.log(1);");

    const escaped = scanAllowedDirectory({ requestedPath: "../", baseDir: tmp });
    assert.equal(escaped.ok, false);
    assert.equal(escaped.skipReasons.outside_root, 1);

    const ok = scanAllowedDirectory({ requestedPath: ".", baseDir: tmp });
    assert.equal(ok.ok, true);
    assert.equal(ok.files.length, 1);
    assert.equal(ok.files[0].name, "note.md");
    assert.ok(ok.skipReasons.protected >= 1);
    assert.equal(ok.skipReasons.binary, 1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("prepareChatAttachments accepts readable text files, redacts secrets, and rejects protected/binary inputs", () => {
  const out = prepareChatAttachments([
    { name: "spec.md", content: "Latency target is under 1 second.\npassword=supersecretvalue99" },
    { name: ".env", content: "OPENAI_API_KEY=sk-1234567890abcdef1234" },
    { name: "raw.txt", content: "abc\u0000def" },
  ]);
  assert.equal(out.attachments.length, 1);
  assert.equal(out.attachments[0].name, "spec.md");
  assert.equal(out.attachments[0].redacted, true);
  assert.equal(out.promptBlock.includes("supersecretvalue99"), false);
  assert.equal(out.promptBlock.includes("[REDACTED]"), true);
  assert.equal(out.rejected.length, 2);
});

const SAMPLE_PNG_BYTES = Buffer.from([
  0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
  0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52,
]);
const SAMPLE_JPEG_BYTES = Buffer.from([
  0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46,
  0x49, 0x46, 0x00, 0x01, 0x01, 0x01, 0x00, 0x48,
]);
const SAMPLE_PNG_URL = `data:image/png;base64,${SAMPLE_PNG_BYTES.toString("base64")}`;
const SAMPLE_JPEG_URL = `data:image/jpeg;base64,${SAMPLE_JPEG_BYTES.toString("base64")}`;

test("prepareChatMedia accepts valid PNG/JPEG photos and rejects SVG or spoofed MIME headers", () => {
  const svgUrl = `data:image/svg+xml;base64,${Buffer.from("<svg xmlns='http://www.w3.org/2000/svg'></svg>").toString("base64")}`;
  const spoofedJpeg = `data:image/jpeg;base64,${SAMPLE_PNG_BYTES.toString("base64")}`;
  const bogusPng = `data:image/png;base64,${Buffer.from("not-actually-a-png-file-at-all").toString("base64")}`;

  const out = prepareChatMedia([
    { kind: "image", name: "photo.png", width: 640, height: 480, data_url: SAMPLE_PNG_URL },
    { kind: "image", name: "shot.jpg", data_url: SAMPLE_JPEG_URL },
    { kind: "image", name: "vector.svg", data_url: svgUrl },
    { kind: "image", name: "spoof.jpg", data_url: spoofedJpeg },
    { kind: "image", name: "fake.png", data_url: bogusPng },
  ]);

  assert.equal(out.mediaMeta.length, 2);
  assert.equal(out.frameCount, 2);
  assert.equal(out.rejected.length, 3);
  assert.equal(out.mediaMeta[0].mime, "image/png");
  assert.equal(out.mediaMeta[0].width, 640);
  assert.equal(out.mediaMeta[1].mime, "image/jpeg");
  assert.equal(out.openaiParts.filter((p) => p.type === "image_url").length, 2);
  assert.equal(out.anthropicParts.filter((p) => p.type === "image").length, 2);
});

test("prepareChatMedia labels video keyframes chronologically and enforces MAX_TOTAL_FRAMES cap", () => {
  const out = prepareChatMedia([
    {
      kind: "video",
      name: "clip.mp4",
      mime: "video/mp4",
      duration_sec: 4.2,
      frames: [
        { timestamp_sec: 0.5, data_url: SAMPLE_JPEG_URL },
        { timestamp_sec: 2.5, data_url: SAMPLE_JPEG_URL },
      ],
    },
  ]);

  assert.equal(out.mediaMeta.length, 1);
  assert.equal(out.mediaMeta[0].kind, "video");
  assert.equal(out.mediaMeta[0].frame_count, 2);
  assert.equal(out.mediaMeta[0].duration_sec, 4.2);
  assert.equal(out.frameCount, 2);
  assert.ok(out.openaiParts.some((p) => p.type === "text" && p.text.includes("Frame at 0.5s:")));
  assert.ok(out.openaiParts.some((p) => p.type === "text" && p.text.includes("Frame at 2.5s:")));

  const manyFrames = Array.from({ length: MAX_TOTAL_FRAMES + 5 }, (_, i) => ({
    timestamp_sec: i,
    data_url: SAMPLE_JPEG_URL,
  }));
  const capped = prepareChatMedia([
    { kind: "video", name: "long.mp4", duration_sec: 20, frames: manyFrames },
  ]);
  assert.equal(capped.frameCount, MAX_TOTAL_FRAMES);
  assert.equal(capped.mediaMeta[0].frame_count, MAX_TOTAL_FRAMES);
});

