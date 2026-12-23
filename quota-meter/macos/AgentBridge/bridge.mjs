import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const installedBridge = join(import.meta.dirname, "node_modules", "@rodolfonobrega", "agentbridge",
  "dist", "bridge", "mcp.js");
const { serve } = await import(pathToFileURL(installedBridge));
const preference = join(homedir(), "Library", "Application Support", "AI Quota Meter", "gemini-model");
const env = { ...process.env };
const configuredModel = env.AGENTBRIDGE_MODEL_AGY;

Object.defineProperty(env, "AGENTBRIDGE_MODEL_AGY", {
  enumerable: true,
  get() {
    try {
      const model = readFileSync(preference, "utf8").trim();
      if (/^gemini-[a-z0-9]+(?:[.-][a-z0-9]+)*$/.test(model) && !model.split("-").includes("orchestrator")) {
        return model;
      }
    } catch (error) {
      if (error.code !== "ENOENT") process.stderr.write("AI 额度：无法读取 Gemini 默认模型。\n");
    }
    return configuredModel;
  },
});

// Keep the MCP stream separate from provider diagnostics, as in the standard bridge launcher.
const write = process.stdout.write.bind(process.stdout);
process.stdout.write = process.stderr.write.bind(process.stderr);
for (const level of ["log", "info", "debug"]) {
  console[level] = console.error.bind(console);
}
const { shutdown } = serve({ output: { write }, env, exitOnEnd: true });
for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) {
  process.on(signal, () => shutdown());
}
