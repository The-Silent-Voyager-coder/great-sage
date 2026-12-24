import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

/**
 * Pure document ingestion and safe file-attachment engine for Great Sage.
 * Implements deterministic line-packing chunking, SHA-256 hash idempotence,
 * binary/protected/vendor/path-traversal filtering, and secret detection/redaction.
 */

export const ALLOWED_EXTENSIONS = new Set([
  ".md", ".markdown", ".txt", ".rst", ".json", ".yaml", ".yml", ".toml",
  ".csv", ".tsv", ".xml", ".html", ".htm", ".css", ".js", ".mjs", ".cjs",
  ".ts", ".tsx", ".jsx", ".py", ".go", ".rs", ".java", ".c", ".h", ".cpp",
  ".hpp", ".cs", ".rb", ".php", ".sh", ".ps1", ".sql", ".ini", ".cfg",
  ".conf", ".log", ".graphql", ".proto", ".dockerfile",
]);

export const DENIED_DIRS = new Set([
  ".git", ".hg", ".svn", "node_modules", "__pycache__", ".pytest_cache",
  ".mypy_cache", "dist", "build", ".next", ".nuxt", ".venv", "venv",
  "coverage", ".cache", ".aistudio",
]);

const PROTECTED_BASENAMES = new Set([
  "sage-memory.db", "sage-chat.db", "sage-memory.db-wal", "sage-memory.db-shm",
  ".env", ".env.local", ".env.production", ".env.development", ".env.test",
  "credentials.json", "secrets.json", "service-account.json",
  "id_rsa", "id_ed25519", "id_dsa", "id_ecdsa", ".netrc", ".npmrc",
]);

const PROTECTED_EXTS = new Set([
  ".pem", ".key", ".pfx", ".p12", ".keystore", ".jks", ".crt",
  ".db", ".sqlite", ".sqlite3", ".wal", ".shm", ".exe", ".dll", ".so", ".bin",
]);

const SECRET_PATTERNS = [
  /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g,
  /\b(?:sk|nvapi|ghp|gho|ghu|ghs|xoxb|xoxp|AKIA|AIza)[A-Za-z0-9_\-]{12,}\b/g,
  /(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}/gi,
  /((?:api[_-]?key|secret|password|passwd|auth[_-]?token|private[_-]?key)\s*[:=]\s*["']?)[^\s"',;\r\n]{6,}/gi,
];

export const DEFAULT_MAX_FILE_BYTES = 512 * 1024;
export const MAX_FILE_BYTES_CEILING = 2 * 1024 * 1024;
export const DEFAULT_MAX_FILES = 50;
export const MAX_FILES_CEILING = 200;
export const DEFAULT_MAX_CHUNKS = 50;
export const MAX_CHUNKS_CEILING = 200;
export const DEFAULT_CHUNK_CHARS = 1200;
export const MIN_CHUNK_CHARS = 200;
export const MAX_CHUNK_CHARS = 4000;
export const MAX_TOTAL_SCAN_BYTES = 8 * 1024 * 1024;

export const MAX_CHAT_ATTACHMENTS = 5;
export const MAX_CHAT_FILE_CHARS = 12_000;
export const MAX_CHAT_TOTAL_CHARS = 24_000;

export function sanitizeFileName(raw) {
  const base = String(raw || "").replace(/\\/g, "/").split("/").filter(Boolean).pop() || "untitled.txt";
  return base.replace(/[\x00-\x1f\x7f]/g, "").slice(0, 120) || "untitled.txt";
}

export function getExtension(fileName) {
  const base = sanitizeFileName(fileName).toLowerCase();
  if (base === "dockerfile" || base === "makefile") return ".txt";
  return path.extname(base);
}

export function isSupportedExtension(fileName) {
  const ext = getExtension(fileName);
  return ALLOWED_EXTENSIONS.has(ext);
}

export function isProtectedPath(relOrName) {
  const normalized = String(relOrName || "").replace(/\\/g, "/");
  const parts = normalized.split("/").filter(Boolean);
  if (!parts.length) return true;
  for (let i = 0; i < parts.length; i += 1) {
    const seg = parts[i].toLowerCase();
    if (seg === "..") return true;
    if (i < parts.length - 1 && (DENIED_DIRS.has(seg) || seg.startsWith("."))) return true;
  }
  const base = parts[parts.length - 1].toLowerCase();
  if (base.startsWith(".")) return true;
  if (PROTECTED_BASENAMES.has(base)) return true;
  if (base.startsWith(".env") || base.includes("secret") && /\.(json|yaml|yml|ini|cfg|conf|txt|env)$/.test(base)) {
    return true;
  }
  const ext = path.extname(base);
  if (PROTECTED_EXTS.has(ext)) return true;
  return false;
}

export function hasBinaryBytes(input) {
  if (Buffer.isBuffer(input)) {
    const slice = input.subarray(0, 4096);
    return slice.includes(0);
  }
  if (typeof input === "string") {
    return input.slice(0, 4096).includes("\u0000");
  }
  return false;
}

export function scanAndRedactSecrets(text, { redact = true } = {}) {
  let hits = 0;
  let output = String(text || "");
  for (const baseRe of SECRET_PATTERNS) {
    const re = new RegExp(baseRe.source, baseRe.flags);
    output = output.replace(re, (match, prefix) => {
      hits += 1;
      if (!redact) return match;
      if (prefix && typeof prefix === "string" && match.startsWith(prefix)) {
        return `${prefix}[REDACTED]`;
      }
      return "[REDACTED]";
    });
  }
  return { text: output, hits };
}

export function hashChunk(text) {
  return crypto.createHash("sha256").update(String(text || ""), "utf-8").digest("hex");
}

function splitLongLine(line, limit) {
  const parts = [];
  let rest = line;
  while (rest.length > limit) {
    let cut = rest.lastIndexOf(" ", limit);
    if (cut < Math.floor(limit * 0.5)) cut = limit;
    parts.push(rest.slice(0, cut).trimEnd());
    rest = rest.slice(cut).trimStart();
  }
  if (rest) parts.push(rest);
  return parts;
}

/**
 * Deterministic line-packing chunker matching docs/MEMORY.md.
 * Lines are packed up to chunkChars; oversized lines split on nearby whitespace.
 */
export function chunkTextDeterministic(text, chunkChars = DEFAULT_CHUNK_CHARS) {
  const limit = Math.min(MAX_CHUNK_CHARS, Math.max(MIN_CHUNK_CHARS, Math.floor(Number(chunkChars) || DEFAULT_CHUNK_CHARS)));
  const normalized = String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (!normalized.trim()) return [];

  const rawLines = normalized.split("\n");
  const lines = [];
  for (const line of rawLines) {
    if (line.length > limit) {
      lines.push(...splitLongLine(line, limit));
    } else {
      lines.push(line);
    }
  }

  const chunks = [];
  let buffer = "";
  for (const line of lines) {
    const candidate = buffer ? `${buffer}\n${line}` : line;
    if (candidate.length <= limit) {
      buffer = candidate;
    } else {
      if (buffer.trim()) chunks.push(buffer.trim());
      buffer = line;
    }
  }
  if (buffer.trim()) chunks.push(buffer.trim());
  return chunks;
}

export function isStrictlyInsideBase(targetPath, baseDir) {
  const base = path.resolve(baseDir);
  const resolved = path.resolve(targetPath);
  return resolved === base || resolved.startsWith(base + path.sep);
}

/**
 * Safely scans a file or directory strictly inside an allowed workspace base.
 */
export function scanAllowedDirectory({
  requestedPath,
  baseDir,
  maxFiles = DEFAULT_MAX_FILES,
  maxFileBytes = DEFAULT_MAX_FILE_BYTES,
  maxTotalBytes = MAX_TOTAL_SCAN_BYTES,
}) {
  const skipReasons = {};
  const addSkip = (reason) => {
    skipReasons[reason] = (skipReasons[reason] || 0) + 1;
  };
  const files = [];
  let truncated = false;
  let totalBytes = 0;

  const base = path.resolve(baseDir);
  const raw = String(requestedPath || ".").trim() || ".";
  const resolvedRoot = path.isAbsolute(raw) ? path.resolve(raw) : path.resolve(base, raw);
  if (!isStrictlyInsideBase(resolvedRoot, base)) {
    return { ok: false, error: "path is outside the allowed workspace root", skipReasons: { outside_root: 1 }, files: [], truncated: false };
  }
  if (!fs.existsSync(resolvedRoot)) {
    return { ok: false, error: "path does not exist in workspace", skipReasons: {}, files: [], truncated: false };
  }

  const safeMaxFiles = Math.min(MAX_FILES_CEILING, Math.max(1, Math.floor(Number(maxFiles) || DEFAULT_MAX_FILES)));
  const safeMaxFileBytes = Math.min(MAX_FILE_BYTES_CEILING, Math.max(1024, Math.floor(Number(maxFileBytes) || DEFAULT_MAX_FILE_BYTES)));

  function visit(fullPath) {
    if (files.length >= safeMaxFiles || totalBytes >= maxTotalBytes) {
      truncated = true;
      return;
    }
    let st;
    try {
      st = fs.lstatSync(fullPath);
    } catch {
      addSkip("error");
      return;
    }
    if (st.isSymbolicLink()) {
      addSkip("outside_root");
      return;
    }
    const rel = path.relative(base, fullPath).replace(/\\/g, "/");
    if (st.isDirectory()) {
      const dirName = path.basename(fullPath).toLowerCase();
      if (fullPath !== resolvedRoot && (DENIED_DIRS.has(dirName) || dirName.startsWith("."))) {
        addSkip("protected");
        return;
      }
      let entries = [];
      try {
        entries = fs.readdirSync(fullPath).sort((a, b) => a.localeCompare(b));
      } catch {
        addSkip("error");
        return;
      }
      for (const entry of entries) {
        if (files.length >= safeMaxFiles || totalBytes >= maxTotalBytes) {
          truncated = true;
          break;
        }
        visit(path.join(fullPath, entry));
      }
      return;
    }
    if (!st.isFile()) return;
    if (isProtectedPath(rel)) {
      addSkip("protected");
      return;
    }
    if (!isSupportedExtension(rel)) {
      addSkip("unsupported");
      return;
    }
    if (st.size > safeMaxFileBytes) {
      addSkip("too_large");
      return;
    }
    if (totalBytes + st.size > maxTotalBytes) {
      truncated = true;
      return;
    }
    let buf;
    try {
      buf = fs.readFileSync(fullPath);
    } catch {
      addSkip("error");
      return;
    }
    if (hasBinaryBytes(buf)) {
      addSkip("binary");
      return;
    }
    const content = buf.toString("utf-8");
    if (!content.trim()) {
      addSkip("empty");
      return;
    }
    totalBytes += buf.byteLength;
    files.push({
      name: path.basename(rel),
      source: rel,
      content,
      size_bytes: buf.byteLength,
    });
  }

  visit(resolvedRoot);
  return { ok: true, root: path.relative(base, resolvedRoot).replace(/\\/g, "/") || ".", files, skipReasons, truncated };
}

/**
 * Validates, redacts, chunks, and deduplicates documents against existing active memories.
 * Never mutates the memory store.
 */
export function buildIngestionPreview({
  files = [],
  existingMemories = [],
  chunkChars = DEFAULT_CHUNK_CHARS,
  maxChunks = DEFAULT_MAX_CHUNKS,
  maxFileBytes = DEFAULT_MAX_FILE_BYTES,
  confidence = 0.85,
  replace = false,
  redactSecrets = true,
  initialSkipReasons = {},
  initialTruncated = false,
}) {
  const skipReasons = { ...initialSkipReasons };
  const addSkip = (reason, count = 1) => {
    if (count > 0) skipReasons[reason] = (skipReasons[reason] || 0) + count;
  };

  const safeChunkChars = Math.min(MAX_CHUNK_CHARS, Math.max(MIN_CHUNK_CHARS, Math.floor(Number(chunkChars) || DEFAULT_CHUNK_CHARS)));
  const safeMaxChunks = Math.min(MAX_CHUNKS_CEILING, Math.max(1, Math.floor(Number(maxChunks) || DEFAULT_MAX_CHUNKS)));
  const safeMaxFileBytes = Math.min(MAX_FILE_BYTES_CEILING, Math.max(1024, Math.floor(Number(maxFileBytes) || DEFAULT_MAX_FILE_BYTES)));
  const safeConfidence = Number.isFinite(Number(confidence))
    ? Math.min(1, Math.max(0, Number(confidence)))
    : 0.85;

  const active = (Array.isArray(existingMemories) ? existingMemories : []).filter((m) => m && !m.deleted);
  const existingHashes = new Set();
  const existingBySource = new Map();
  for (const m of active) {
    const h = m.metadata?.content_hash;
    if (typeof h === "string" && h) existingHashes.add(h);
    const src = String(m.source || "");
    if (m.provenance === "document" && src) {
      if (!existingBySource.has(src)) existingBySource.set(src, []);
      existingBySource.get(src).push(m.id);
    }
  }

  const seenInBatch = new Set();
  const chunks = [];
  const replaceIds = new Set();
  const docSummaries = [];
  let filesScanned = 0;
  let secretWarnings = 0;
  let skippedUnchanged = 0;
  let truncated = Boolean(initialTruncated);

  for (const file of (Array.isArray(files) ? files : []).slice(0, MAX_FILES_CEILING)) {
    const rawName = String(file?.source || file?.name || "").replace(/\\/g, "/").trim();
    const docName = sanitizeFileName(file?.name || rawName);
    const source = rawName ? rawName.slice(0, 240) : docName;
    if (!rawName || isProtectedPath(rawName)) {
      addSkip("protected");
      continue;
    }
    if (!isSupportedExtension(docName)) {
      addSkip("unsupported");
      continue;
    }
    if (typeof file?.content !== "string") {
      addSkip("error");
      continue;
    }
    const byteLen = Buffer.byteLength(file.content, "utf-8");
    if (byteLen > safeMaxFileBytes) {
      addSkip("too_large");
      continue;
    }
    if (hasBinaryBytes(file.content)) {
      addSkip("binary");
      continue;
    }
    if (!file.content.trim()) {
      addSkip("empty");
      continue;
    }

    filesScanned += 1;
    const scan = scanAndRedactSecrets(file.content, { redact: redactSecrets });
    if (scan.hits > 0) secretWarnings += scan.hits;

    const rawChunks = chunkTextDeterministic(scan.text, safeChunkChars);
    if (!rawChunks.length) {
      addSkip("empty");
      continue;
    }

    const ext = getExtension(docName);
    let docNew = 0;
    let docSkipped = 0;
    const docReplace = replace ? (existingBySource.get(source) || []) : [];
    for (const id of docReplace) replaceIds.add(id);

    for (let i = 0; i < rawChunks.length; i += 1) {
      const content = rawChunks[i];
      const fullHash = hashChunk(content);
      const isDuplicate = seenInBatch.has(fullHash) || (!replace && existingHashes.has(fullHash));
      if (isDuplicate) {
        docSkipped += 1;
        skippedUnchanged += 1;
        addSkip("unchanged");
        continue;
      }
      if (chunks.length >= safeMaxChunks) {
        truncated = true;
        addSkip("chunk_budget");
        continue;
      }
      seenInBatch.add(fullHash);
      docNew += 1;
      chunks.push({
        source,
        document_name: docName,
        extension: ext,
        chunk_index: i,
        chunk_count: rawChunks.length,
        content,
        content_hash: fullHash,
        short_hash: fullHash.slice(0, 12),
        bytes: Buffer.byteLength(content, "utf-8"),
        chars: content.length,
        redacted: scan.hits > 0 && redactSecrets,
        confidence: safeConfidence,
        excerpt: content.slice(0, 180) + (content.length > 180 ? "…" : ""),
      });
    }

    docSummaries.push({
      source,
      document_name: docName,
      total_chunks: rawChunks.length,
      new_chunks: docNew,
      skipped_unchanged: docSkipped,
      replaced_chunks: docReplace.length,
      secret_hits: scan.hits,
    });
  }

  return {
    files_scanned: filesScanned,
    documents: docSummaries,
    new_chunks: chunks.length,
    skipped_unchanged: skippedUnchanged,
    replaced_chunks: replaceIds.size,
    secret_warnings: secretWarnings,
    redacted: Boolean(redactSecrets && secretWarnings > 0),
    truncated,
    skip_reasons: skipReasons,
    chunk_chars: safeChunkChars,
    max_chunks: safeMaxChunks,
    confidence: safeConfidence,
    replace: Boolean(replace),
    replace_ids: Array.from(replaceIds),
    chunks,
  };
}

/**
 * Validates and sanitizes files dropped into Chat so Great Sage can read them
 * for the current turn without saving them to Memory or leaking secrets.
 */
export function prepareChatAttachments(rawAttachments = []) {
  if (!Array.isArray(rawAttachments) || rawAttachments.length === 0) {
    return { attachments: [], rejected: [], promptBlock: "" };
  }
  const attachments = [];
  const rejected = [];
  let totalChars = 0;

  for (const raw of rawAttachments.slice(0, MAX_CHAT_ATTACHMENTS)) {
    const name = sanitizeFileName(raw?.name);
    if (isProtectedPath(name)) {
      rejected.push({ name, reason: "protected file type blocked" });
      continue;
    }
    if (!isSupportedExtension(name)) {
      rejected.push({ name, reason: "unsupported file extension" });
      continue;
    }
    if (typeof raw?.content !== "string" || !raw.content.trim()) {
      rejected.push({ name, reason: "empty or unreadable file" });
      continue;
    }
    if (hasBinaryBytes(raw.content)) {
      rejected.push({ name, reason: "binary file rejected" });
      continue;
    }
    const scan = scanAndRedactSecrets(raw.content, { redact: true });
    const remaining = MAX_CHAT_TOTAL_CHARS - totalChars;
    if (remaining <= 0) {
      rejected.push({ name, reason: "total attachment size limit reached" });
      break;
    }
    const allowedChars = Math.min(MAX_CHAT_FILE_CHARS, remaining);
    const truncated = scan.text.length > allowedChars;
    const excerpt = scan.text.slice(0, allowedChars);
    totalChars += excerpt.length;
    attachments.push({
      name,
      bytes: Buffer.byteLength(raw.content, "utf-8"),
      chars: excerpt.length,
      lines: raw.content.split(/\r?\n/).length,
      truncated,
      redacted: scan.hits > 0,
      secret_hits: scan.hits,
      content: excerpt,
    });
  }

  if (!attachments.length) {
    return { attachments: [], rejected, promptBlock: "" };
  }

  const parts = attachments.map(
    (a) =>
      `<attached_file name="${a.name.replace(/"/g, "'")}" chars="${a.chars}" lines="${a.lines}" truncated="${a.truncated}" redacted="${a.redacted}">\n${a.content}\n</attached_file>`
  );
  const promptBlock = [
    "ATTACHED FILES PROVIDED BY OPERATOR FOR THIS TURN ONLY (read directly; do not invent content beyond what appears below; not saved to Memory):",
    ...parts,
  ].join("\n\n");

  return { attachments, rejected, promptBlock };
}

export const ALLOWED_IMAGE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
]);
export const MAX_MEDIA_ITEMS = 6;
export const MAX_TOTAL_FRAMES = 12;
export const MAX_SINGLE_IMAGE_BYTES = 2.5 * 1024 * 1024;
export const MAX_TOTAL_MEDIA_BYTES = 8 * 1024 * 1024;

function matchesImageMagicBytes(buf, mime) {
  if (!Buffer.isBuffer(buf) || buf.length < 12) return false;
  if (mime === "image/png") {
    return buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4e && buf[3] === 0x47;
  }
  if (mime === "image/jpeg") {
    return buf[0] === 0xff && buf[1] === 0xd8 && buf[2] === 0xff;
  }
  if (mime === "image/gif") {
    const hdr = buf.subarray(0, 6).toString("ascii");
    return hdr === "GIF87a" || hdr === "GIF89a";
  }
  if (mime === "image/webp") {
    return buf.subarray(0, 4).toString("ascii") === "RIFF" && buf.subarray(8, 12).toString("ascii") === "WEBP";
  }
  return false;
}

function validateImageDataUrl(dataUrl) {
  if (typeof dataUrl !== "string") return { ok: false, reason: "invalid image data" };
  const match = dataUrl.match(/^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=\s]+)$/);
  if (!match) return { ok: false, reason: "unsupported image format (use PNG, JPEG, WebP, or GIF)" };
  const mime = match[1].toLowerCase();
  if (!ALLOWED_IMAGE_MIMES.has(mime)) return { ok: false, reason: "disallowed image MIME type" };
  const cleanB64 = match[2].replace(/\s+/g, "");
  let buf;
  try {
    buf = Buffer.from(cleanB64, "base64");
  } catch {
    return { ok: false, reason: "malformed base64 image data" };
  }
  if (!buf.length || buf.length > MAX_SINGLE_IMAGE_BYTES) {
    return { ok: false, reason: "image exceeds 2.5 MiB decoded limit" };
  }
  if (!matchesImageMagicBytes(buf, mime)) {
    return { ok: false, reason: "image header does not match declared format" };
  }
  return { ok: true, mime, base64: cleanB64, bytes: buf.length, dataUrl: `data:${mime};base64,${cleanB64}` };
}

/**
 * Validates photos and client-extracted video keyframes for multimodal vision models.
 * Returns OpenAI-compatible and Anthropic-native content parts plus compact metadata.
 */
export function prepareChatMedia(rawMedia = []) {
  if (!Array.isArray(rawMedia) || rawMedia.length === 0) {
    return { mediaMeta: [], openaiParts: [], anthropicParts: [], rejected: [], frameCount: 0 };
  }
  const mediaMeta = [];
  const openaiParts = [];
  const anthropicParts = [];
  const rejected = [];
  let totalBytes = 0;
  let frameCount = 0;

  for (const raw of rawMedia.slice(0, MAX_MEDIA_ITEMS)) {
    const name = sanitizeFileName(raw?.name);
    const kind = raw?.kind === "video" ? "video" : "image";

    if (kind === "image") {
      if (frameCount >= MAX_TOTAL_FRAMES) {
        rejected.push({ name, reason: `max ${MAX_TOTAL_FRAMES} images/frames per turn` });
        continue;
      }
      const checked = validateImageDataUrl(raw?.data_url);
      if (!checked.ok) {
        rejected.push({ name, reason: checked.reason });
        continue;
      }
      if (totalBytes + checked.bytes > MAX_TOTAL_MEDIA_BYTES) {
        rejected.push({ name, reason: "total media payload limit reached" });
        continue;
      }
      totalBytes += checked.bytes;
      frameCount += 1;
      openaiParts.push({ type: "text", text: `[Attached photo: ${name}]` });
      openaiParts.push({ type: "image_url", image_url: { url: checked.dataUrl } });
      anthropicParts.push({ type: "text", text: `[Attached photo: ${name}]` });
      anthropicParts.push({ type: "image", source: { type: "base64", media_type: checked.mime, data: checked.base64 } });
      mediaMeta.push({
        kind: "image",
        name,
        mime: checked.mime,
        bytes: checked.bytes,
        width: Number.isFinite(Number(raw?.width)) ? Math.round(Number(raw.width)) : null,
        height: Number.isFinite(Number(raw?.height)) ? Math.round(Number(raw.height)) : null,
        frame_count: 1,
      });
    } else {
      const rawFrames = Array.isArray(raw?.frames) ? raw.frames : [];
      if (!rawFrames.length) {
        rejected.push({ name, reason: "no readable keyframes extracted from video" });
        continue;
      }
      const validFrames = [];
      for (const f of rawFrames) {
        if (frameCount + validFrames.length >= MAX_TOTAL_FRAMES) break;
        const checked = validateImageDataUrl(f?.data_url);
        if (!checked.ok) continue;
        if (totalBytes + checked.bytes > MAX_TOTAL_MEDIA_BYTES) break;
        totalBytes += checked.bytes;
        const ts = Number.isFinite(Number(f?.timestamp_sec)) ? Math.max(0, Number(f.timestamp_sec)) : 0;
        validFrames.push({ ...checked, timestamp_sec: Number(ts.toFixed(1)) });
      }
      if (!validFrames.length) {
        rejected.push({ name, reason: "video frames failed validation or exceeded size limit" });
        continue;
      }
      const dur = Number.isFinite(Number(raw?.duration_sec)) ? Number(Number(raw.duration_sec).toFixed(1)) : null;
      const header = `[Attached video: ${name}${dur !== null ? ` (${dur}s)` : ""} — ${validFrames.length} sampled keyframes in chronological order]`;
      openaiParts.push({ type: "text", text: header });
      anthropicParts.push({ type: "text", text: header });
      for (const vf of validFrames) {
        const label = `Frame at ${vf.timestamp_sec}s:`;
        openaiParts.push({ type: "text", text: label });
        openaiParts.push({ type: "image_url", image_url: { url: vf.dataUrl } });
        anthropicParts.push({ type: "text", text: label });
        anthropicParts.push({ type: "image", source: { type: "base64", media_type: vf.mime, data: vf.base64 } });
      }
      frameCount += validFrames.length;
      mediaMeta.push({
        kind: "video",
        name,
        mime: typeof raw?.mime === "string" ? raw.mime.slice(0, 40) : "video",
        bytes: Number.isFinite(Number(raw?.bytes)) ? Math.round(Number(raw.bytes)) : totalBytes,
        duration_sec: dur,
        frame_count: validFrames.length,
      });
    }
  }

  return { mediaMeta, openaiParts, anthropicParts, rejected, frameCount };
}
