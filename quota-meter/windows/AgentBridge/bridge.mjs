import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const main = process.argv[2];
const appData = process.env.LOCALAPPDATA;
const preference = process.argv[3] ?? (appData && join(appData, "AI Quota Meter", "gemini-model"));
if (!main || !preference) throw new Error("AI 额度: 本机 AgentBridge 或模型设置路径不可用。");
const { serve } = await import(pathToFileURL(resolve(dirname(main), "../bridge/mcp.js")));
const env = { ...process.env };
const configured = env.AGENTBRIDGE_MODEL_AGY;

Object.defineProperty(env, "AGENTBRIDGE_MODEL_AGY", {
  enumerable: true,
  get() {
    try {
      const model = readFileSync(preference, "utf8").trim();
      if (/^gemini-[a-z0-9]+(?:[.-][a-z0-9]+)*$/.test(model) && !model.split("-").includes("orchestrator")) return model;
    } catch (error) {
      if (error.code !== "ENOENT") process.stderr.write("AI 额度：无法读取 Gemini 默认模型。\n");
    }
    return configured;
  },
});

const write = process.stdout.write.bind(process.stdout);
process.stdout.write = process.stderr.write.bind(process.stderr);
for (const level of ["log", "info", "debug"]) console[level] = console.error.bind(console);
const { shutdown } = serve({ output: { write }, env, exitOnEnd: true });
for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) process.on(signal, () => shutdown());
