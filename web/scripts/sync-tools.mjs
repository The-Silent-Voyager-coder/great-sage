#!/usr/bin/env node
/**
 * Sync web/data/tools.json from the Python tool registry (single source of
 * truth for tool ids, risk levels, categories, and descriptions).
 *
 * Usage: npm run sync:tools
 * Override the interpreter with GREATSAGE_PYTHON or the config with
 * GREATSAGE_CONFIG.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(webDir, "..");

function defaultPython() {
  const venv = process.platform === "win32"
    ? path.join(repoRoot, ".venv", "Scripts", "python.exe")
    : path.join(repoRoot, ".venv", "bin", "python");
  return fs.existsSync(venv) ? venv : "python";
}

const python = process.env.GREATSAGE_PYTHON || defaultPython();
const defaultConfig = path.join(repoRoot, "config", "sage.yaml");
const configPath = process.env.GREATSAGE_CONFIG || (fs.existsSync(defaultConfig) ? defaultConfig : "");
const args = ["-m", "greatsage", "tools", "list", "--json"];
if (configPath) args.push("--config", configPath);

const result = spawnSync(python, args, {
  cwd: repoRoot,
  encoding: "utf8",
  maxBuffer: 4 * 1024 * 1024,
  env: { ...process.env, PYTHONIOENCODING: "utf-8" },
});
if (result.error) {
  console.error(`sync-tools: could not run ${python}: ${result.error.message}`);
  process.exit(1);
}
if (result.status !== 0) {
  console.error(`sync-tools: Python registry export failed (exit ${result.status})`);
  if (result.stderr) console.error(result.stderr.trim().slice(0, 1000));
  process.exit(1);
}

let parsed;
try {
  parsed = JSON.parse(result.stdout);
} catch (err) {
  console.error(`sync-tools: Python output was not valid JSON: ${err.message}`);
  process.exit(1);
}
const toolList = Array.isArray(parsed) ? parsed : parsed?.tools;
if (!Array.isArray(toolList) || toolList.length === 0) {
  console.error("sync-tools: Python registry export contained no tools");
  process.exit(1);
}

const catalog = toolList.map((tool) => {
  if (!tool || typeof tool.id !== "string" || !tool.id) {
    console.error("sync-tools: registry entry is missing an id");
    process.exit(1);
  }
  return {
    id: tool.id,
    name: String(tool.name || tool.id),
    description: String(tool.description || ""),
    version: String(tool.version || ""),
    risk_level: String(tool.risk_level || ""),
    category: String(tool.category || ""),
    capabilities: Array.isArray(tool.capabilities) ? tool.capabilities.map(String) : [],
    input_schema: tool.input_schema && typeof tool.input_schema === "object" ? tool.input_schema : {},
    output_schema: tool.output_schema && typeof tool.output_schema === "object" ? tool.output_schema : {},
  };
});

const outPath = path.join(webDir, "data", "tools.json");
fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(outPath, `${JSON.stringify(catalog, null, 2)}\n`, "utf8");
console.log(`Synced ${catalog.length} tools from the Python registry -> ${path.relative(repoRoot, outPath)}`);
