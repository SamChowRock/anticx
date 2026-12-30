#!/usr/bin/env node
/**
 * Zero-dependency Gemini Web (gemini.google.com) headless CDP runner for AntiCX.
 *
 * Features:
 * 1. Lock-free CDP endpoint sharing (`gemini-web-endpoint.json` + `DevToolsActivePort`)
 *    so login windows and headless runs never collide on Chrome's `SingletonLock`.
 * 2. Warm headless keep-alive browser + lightweight idle/switch watchdog daemon
 *    with pre-warmed composer tabs (<0.5s dispatch latency) and native conversation
 *    URL continuation for follow-ups.
 * 3. Instant multi-line `ClipboardEvent('paste')` prompt injection.
 * 4. Low-latency streaming (`280ms` poll, live thought-card headlines, resilient
 *    markdown delta slicing, and immediate action-bar completion).
 */

import { execFileSync, spawn } from "node:child_process";
import {
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readlinkSync,
  renameSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import process from "node:process";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const DEFAULT_GEMINI_URL = "https://gemini.google.com/app";
const GEMINI_USAGE_URL = "https://gemini.google.com/usage";
const DEFAULT_TIMEOUT_SECONDS = 300;
const DEFAULT_IDLE_TTL_MS = 15 * 60 * 1000;
const MIN_STABLE_MS = 1400;
const POLL_INTERVAL_MS = 280;
const THOUGHT_THROTTLE_MS = 1100;
const MAX_WARM_CONVERSATION_TABS = 2;
const SCRIPT_PATH = fileURLToPath(import.meta.url);

function preferencesDir() {
  if (process.env.ANTICX_PREFERENCES_DIR) {
    return process.env.ANTICX_PREFERENCES_DIR;
  }
  if (process.platform === "darwin") {
    return join(homedir(), "Library", "Application Support", "AI Quota Meter");
  }
  if (process.platform === "win32") {
    return join(
      process.env.LOCALAPPDATA || join(homedir(), "AppData", "Local"),
      "AI Quota Meter",
    );
  }
  return join(homedir(), ".config", "AI Quota Meter");
}

function readPrefText(filename) {
  try {
    return readFileSync(join(preferencesDir(), filename), "utf8").trim();
  } catch {
    return "";
  }
}

function readToggle(filename) {
  const raw = readPrefText(filename).toLowerCase();
  return raw === "on" || raw === "true" || raw === "1";
}

function isAutoOrchestrationEnabled() {
  return readToggle("auto-orchestration");
}

function isGeminiWebOffloadEnabled() {
  return readToggle("gemini-web-offload");
}

function readConfiguredWebModel() {
  const raw = readPrefText("gemini-web-model").toLowerCase();
  if (raw === "helium" || raw === "neon" || raw === "auto") {
    return raw;
  }
  return "auto";
}

function profileDir() {
  return process.env.ANTICX_GEMINI_WEB_PROFILE_DIR || join(preferencesDir(), "gemini-web-profile");
}

function endpointFilePath() {
  return join(preferencesDir(), "gemini-web-endpoint.json");
}

function cachedUaFilePath() {
  return join(preferencesDir(), "gemini-web-ua.txt");
}

function atomicWriteText(filePath, content) {
  try {
    mkdirSync(dirname(filePath), { recursive: true });
    const tmp = `${filePath}.${process.pid}.${Date.now()}.tmp`;
    writeFileSync(tmp, content, { encoding: "utf8", mode: 0o600 });
    renameSync(tmp, filePath);
  } catch {
    // best effort metadata write
  }
}

function atomicWriteJson(filePath, obj) {
  atomicWriteText(filePath, `${JSON.stringify(obj, null, 2)}\n`);
}

function readJsonSafe(filePath) {
  try {
    const parsed = JSON.parse(readFileSync(filePath, "utf8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function unlinkSafe(filePath) {
  try {
    unlinkSync(filePath);
  } catch {
    // ignore
  }
}

function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err?.code === "EPERM";
  }
}

function cleanStaleSingletonLock(dir) {
  if (process.platform === "win32") return null;
  const lockPath = join(dir, "SingletonLock");
  try {
    const st = lstatSync(lockPath);
    if (!st.isSymbolicLink()) return null;
    const target = readlinkSync(lockPath);
    const match = /-(\d+)$/.exec(target);
    if (!match) return null;
    const pid = Number.parseInt(match[1], 10);
    if (isPidAlive(pid)) {
      return pid;
    }
    unlinkSafe(lockPath);
    unlinkSafe(join(dir, "SingletonCookie"));
    unlinkSafe(join(dir, "SingletonSocket"));
    return null;
  } catch {
    return null;
  }
}

function findChromeBinary() {
  const envCandidates = [
    process.env.ANTICX_GEMINI_WEB_BROWSER,
    process.env.ANTICX_TEST_BROWSER,
  ].filter(Boolean);

  const platformCandidates =
    process.platform === "darwin"
      ? [
          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
          "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
          "/Applications/Chromium.app/Contents/MacOS/Chromium",
          "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
          "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
          "/opt/homebrew/bin/chromium",
        ]
      : process.platform === "win32"
        ? [
            join(process.env.PROGRAMFILES || "C:\\Program Files", "Google", "Chrome", "Application", "chrome.exe"),
            join(process.env["PROGRAMFILES(X86)"] || "C:\\Program Files (x86)", "Google", "Chrome", "Application", "chrome.exe"),
            join(process.env.LOCALAPPDATA || join(homedir(), "AppData", "Local"), "Google", "Chrome", "Application", "chrome.exe"),
            join(process.env.PROGRAMFILES || "C:\\Program Files", "Microsoft", "Edge", "Application", "msedge.exe"),
            join(process.env["PROGRAMFILES(X86)"] || "C:\\Program Files (x86)", "Microsoft", "Edge", "Application", "msedge.exe"),
          ]
        : [
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
          ];

  for (const candidate of [...envCandidates, ...platformCandidates]) {
    if (candidate && existsSync(candidate)) {
      return candidate;
    }
  }
  return null;
}

function emitEvent(obj) {
  process.stdout.write(`${JSON.stringify(obj)}\n`);
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function parseArgs(argv) {
  const args = [...argv];
  let command = "ask";
  if (args[0] && !args[0].startsWith("-")) {
    command = args.shift();
  }
  const opts = {
    command,
    timeout: DEFAULT_TIMEOUT_SECONDS,
    headful: process.env.ANTICX_GEMINI_WEB_HEADFUL === "1",
    noKeepAlive: process.env.ANTICX_GEMINI_WEB_KEEPALIVE === "0",
    temporaryChat: process.env.ANTICX_GEMINI_WEB_TEMP !== "0",
    cdpUrl: process.env.ANTICX_GEMINI_WEB_CDP_URL || "",
    url: process.env.ANTICX_GEMINI_WEB_URL || DEFAULT_GEMINI_URL,
    conversationUrl: "",
    model: null,
    prompt: null,
    promptFile: null,
    fallbackPromptFile: null,
    headlessOnly: false,
    port: 0,
    chromePid: 0,
  };
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i];
    if (arg === "--login") {
      opts.command = "login";
    } else if (arg === "--status") {
      opts.command = "status";
    } else if (arg === "--stop") {
      opts.command = "stop";
    } else if (arg === "--headful") {
      opts.headful = true;
    } else if (arg === "--headless") {
      opts.headful = false;
    } else if (arg === "--temp" || arg === "--temporary") {
      opts.temporaryChat = true;
    } else if (arg === "--no-temp" || arg === "--persistent") {
      opts.temporaryChat = false;
    } else if (arg === "--no-keepalive") {
      opts.noKeepAlive = true;
    } else if (arg === "--headless-only") {
      opts.headlessOnly = true;
    } else if (arg === "--timeout" && args[i + 1]) {
      const parsed = Number.parseInt(args[++i], 10);
      if (Number.isFinite(parsed) && parsed > 0) opts.timeout = parsed;
    } else if (arg === "--port" && args[i + 1]) {
      opts.port = Number.parseInt(args[++i], 10) || 0;
    } else if (arg === "--chrome-pid" && args[i + 1]) {
      opts.chromePid = Number.parseInt(args[++i], 10) || 0;
    } else if (arg === "--cdp-url" && args[i + 1]) {
      opts.cdpUrl = args[++i];
    } else if (arg === "--url" && args[i + 1]) {
      opts.url = args[++i];
    } else if (arg === "--conversation-url" && args[i + 1]) {
      opts.conversationUrl = args[++i];
    } else if (arg === "--model" && args[i + 1]) {
      opts.model = args[++i];
    } else if (arg === "--prompt" && args[i + 1] !== undefined) {
      opts.prompt = args[++i];
    } else if (arg === "--prompt-file" && args[i + 1]) {
      opts.promptFile = args[++i];
    } else if (arg === "--fallback-prompt-file" && args[i + 1]) {
      opts.fallbackPromptFile = args[++i];
    } else if (arg === "-h" || arg === "--help") {
      opts.command = "help";
    }
  }
  return opts;
}

class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.seq = 0;
    this.pending = new Map();
  }

  async connect(timeoutMs = 10000) {
    if (typeof WebSocket !== "function") {
      throw new Error("当前 Node 版本不支持内置 WebSocket（需要 Node 22+）。");
    }
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        reject(new Error("连接浏览器 CDP WebSocket 超时。"));
      }, timeoutMs);
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      });
      ws.addEventListener("error", (err) => {
        clearTimeout(timer);
        reject(new Error(`浏览器 CDP 连接失败：${err?.message || "WebSocket error"}`));
      });
      ws.addEventListener("message", (event) => {
        let msg;
        try {
          msg = JSON.parse(String(event.data));
        } catch {
          return;
        }
        if (msg.id && this.pending.has(msg.id)) {
          const entry = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          clearTimeout(entry.timer);
          if (msg.error) {
            entry.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
          } else {
            entry.resolve(msg.result || {});
          }
        }
      });
      ws.addEventListener("close", () => {
        for (const [id, entry] of this.pending) {
          clearTimeout(entry.timer);
          entry.reject(new Error("浏览器 CDP 连接已断开。"));
          this.pending.delete(id);
        }
      });
    });
  }

  send(method, params = {}, timeoutMs = 15000) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error("浏览器 CDP 未连接。"));
    }
    const id = ++this.seq;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP 调用 ${method} 超时。`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression, { awaitPromise = true, timeoutMs = 15000 } = {}) {
    const res = await this.send(
      "Runtime.evaluate",
      {
        expression,
        returnByValue: true,
        awaitPromise,
        userGesture: true,
      },
      timeoutMs,
    );
    if (res.exceptionDetails) {
      const desc =
        res.exceptionDetails.exception?.description ||
        res.exceptionDetails.text ||
        "Page script error";
      throw new Error(desc);
    }
    return res.result?.value;
  }

  close() {
    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        // ignore
      }
      this.ws = null;
    }
  }
}

async function probeCdpBaseUrl(baseUrl, timeoutMs = 1200) {
  if (!baseUrl) return null;
  try {
    const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/json/version`, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

async function listCdpPages(baseUrl, timeoutMs = 2000) {
  try {
    const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/json/list`, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return [];
    const list = await res.json();
    return Array.isArray(list)
      ? list.filter((item) => item?.type === "page" && item?.webSocketDebuggerUrl)
      : [];
  } catch {
    return [];
  }
}

function parsePortFromBaseUrl(baseUrl) {
  try {
    return Number.parseInt(new URL(baseUrl).port, 10) || 0;
  } catch {
    return 0;
  }
}

async function discoverLiveEndpoint(requireManagedProfile = false) {
  const recorded = readJsonSafe(endpointFilePath());
  const savedUrl = String(recorded?.cdp_url || "").replace(/\/+$/, "");
  const matchesProfile = recorded?.profile_dir === profileDir() && /^http:\/\/127\.0\.0\.1:\d+$/.test(savedUrl);
  const baseUrl = !requireManagedProfile || matchesProfile ? savedUrl : "";
  let versionInfo = await probeCdpBaseUrl(baseUrl);
  if (!versionInfo) {
    const recovered = await readNativeChromeEndpoint() ?? await recoverLegacyMacEndpoint();
    if (recovered) {
      rememberBrowser(recovered);
      return recovered;
    }
    // A missed probe does not mean the browser exited. Keep its record and retry once.
    versionInfo = await probeCdpBaseUrl(baseUrl);
  }
  if (!versionInfo) return null;
  return {
    cdpBaseUrl: baseUrl,
    port: parsePortFromBaseUrl(baseUrl),
    pid: Number(recorded.pid) || null,
    headful: typeof recorded.headful === "boolean"
      ? recorded.headful : !String(versionInfo["User-Agent"] || "").includes("HeadlessChrome/"),
    versionInfo,
  };
}

async function readNativeChromeEndpoint() {
  let portText, browserPath;
  try {
    [portText, browserPath] = readFileSync(join(profileDir(), "DevToolsActivePort"), "utf8").split(/\r?\n/);
  } catch {
    return null;
  }
  const port = Number(portText);
  if (!/^\d{1,5}$/.test(portText) || port < 1 || port > 65535 ||
      !/^\/devtools\/browser\/[\w-]+$/.test(browserPath)) return null;
  const cdpBaseUrl = `http://127.0.0.1:${port}`;
  const versionInfo = await probeCdpBaseUrl(cdpBaseUrl);
  // A stale port can belong to another Chrome instance. Match the browser's socket as well.
  if (versionInfo?.webSocketDebuggerUrl !== `ws://127.0.0.1:${port}${browserPath}`) return null;
  return {
    cdpBaseUrl,
    port,
    pid: cleanStaleSingletonLock(profileDir()),
    headful: !String(versionInfo["User-Agent"] || "").includes("HeadlessChrome/"),
    versionInfo,
  };
}

async function recoverLegacyMacEndpoint() {
  // Earlier macOS launches used a fixed port, so Chrome did not write DevToolsActivePort.
  if (process.platform !== "darwin") return null;
  const dir = profileDir();
  const pid = cleanStaleSingletonLock(dir);
  const browser = findChromeBinary();
  if (!pid || !browser) return null;
  let command;
  try {
    command = execFileSync("/bin/ps", ["-ww", "-p", String(pid), "-o", "command="], {
      encoding: "utf8", timeout: 1000, stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    return null;
  }
  const args = `${command} `;
  const port = Number(args.match(/ --remote-debugging-port=(\d+) /)?.[1]);
  if (!command.startsWith(`${browser} `) || !args.includes(` --user-data-dir=${dir} `) ||
      !args.includes(" --remote-debugging-address=127.0.0.1 ") || !(port > 0 && port <= 65535)) return null;
  const cdpBaseUrl = `http://127.0.0.1:${port}`;
  const versionInfo = await probeCdpBaseUrl(cdpBaseUrl);
  if (!versionInfo?.webSocketDebuggerUrl?.startsWith(`ws://127.0.0.1:${port}/devtools/browser/`)) return null;
  return { cdpBaseUrl, port, pid, headful: !/ --headless(?:=\S+)? /.test(args), versionInfo };
}

function rememberBrowser(live) {
  const path = endpointFilePath();
  const recorded = readJsonSafe(path);
  if (recorded?.cdp_url === live.cdpBaseUrl && recorded.profile_dir === profileDir()) return;
  atomicWriteJson(path, {
    cdp_url: live.cdpBaseUrl,
    port: live.port,
    pid: live.pid || null,
    headful: live.headful,
    profile_dir: profileDir(),
    started_at: new Date().toISOString(),
    last_active_at: Date.now(),
    active_requests: 0,
  });
}

function updateEndpointActivity(deltaActiveRequests = 0, expectedEndpoint = null) {
  const epPath = endpointFilePath();
  const recorded = readJsonSafe(epPath);
  if (!recorded || (expectedEndpoint && recorded.cdp_url !== expectedEndpoint)) return;
  const currentActive = Math.max(0, Number(recorded.active_requests || 0) + deltaActiveRequests);
  atomicWriteJson(epPath, {
    ...recorded,
    last_active_at: Date.now(),
    active_requests: currentActive,
  });
}

async function closeBrowserGracefully(live) {
  if (!live) return;
  const browserWs = live.versionInfo?.webSocketDebuggerUrl;
  if (browserWs) {
    const client = new CdpClient(browserWs);
    try {
      await client.connect(1500);
      await client.send("Browser.close", {}, 1500);
    } catch {
      // fallback below
    } finally {
      client.close();
    }
  }

  const waitDeadline = Date.now() + 2500;
  while (Date.now() < waitDeadline) {
    const stillUp = await probeCdpBaseUrl(live.cdpBaseUrl, 350);
    const pidUp = live.pid ? isPidAlive(live.pid) : false;
    if (!stillUp && !pidUp) break;
    await delay(100);
  }

  if (live.pid && isPidAlive(live.pid)) {
    try {
      process.kill(live.pid, "SIGTERM");
    } catch {
      // ignore
    }
    await delay(250);
  }

  const stillRunning = isPidAlive(live.pid) || await probeCdpBaseUrl(live.cdpBaseUrl, 350);
  const ep = readJsonSafe(endpointFilePath());
  if (!stillRunning && ep?.cdp_url === live.cdpBaseUrl && (!ep.pid || ep.pid === live.pid)) {
    unlinkSafe(endpointFilePath());
  }
  cleanStaleSingletonLock(profileDir());
}

async function waitForCdpEndpoint(probe, timeoutMs, childProc = null) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const endpoint = await probe();
    if (endpoint) return endpoint;
    if (childProc && (childProc.exitCode !== null || childProc.signalCode)) {
      const lockPid = cleanStaleSingletonLock(profileDir());
      const hint = lockPid
        ? `（专用 Chrome PID ${lockPid} 正在使用配置目录）`
        : "（请检查专用 Gemini 登录窗口是否被旧版无调试端口的 Chrome 占用）";
      throw new Error(`Chrome 启动后立即退出${hint}。`);
    }
    await delay(120);
  }
  throw new Error("等待 Chrome 调试端口就绪超时。");
}

function normalizeCleanUserAgent(rawUa) {
  const clean = String(rawUa || "").replace("HeadlessChrome/", "Chrome/").trim();
  if (clean && clean.includes("Chrome/")) {
    atomicWriteText(cachedUaFilePath(), `${clean}\n`);
  }
  return clean;
}

function readCachedCleanUserAgent() {
  try {
    const cached = readFileSync(cachedUaFilePath(), "utf8").trim();
    return cached.includes("Chrome/") && !cached.includes("HeadlessChrome/") ? cached : "";
  } catch {
    return "";
  }
}

async function createBlankTargetPage(baseUrl) {
  const createUrl = `${baseUrl}/json/new?${encodeURIComponent("about:blank")}`;
  let target = null;
  try {
    const putRes = await fetch(createUrl, { method: "PUT", signal: AbortSignal.timeout(4000) });
    if (putRes.ok) target = await putRes.json();
  } catch {
    // fallback to GET
  }
  if (!target) {
    try {
      const getRes = await fetch(createUrl, { signal: AbortSignal.timeout(4000) });
      if (getRes.ok) target = await getRes.json();
    } catch {
      // ignore
    }
  }
  if (!target?.webSocketDebuggerUrl) {
    throw new Error("无法在 Chrome 中打开新页面标签。");
  }
  return target;
}

async function closeTargetPage(baseUrl, targetId) {
  if (!baseUrl || !targetId) return;
  try {
    await fetch(`${baseUrl}/json/close/${targetId}`, { signal: AbortSignal.timeout(1500) });
  } catch {
    // ignore
  }
}

function isFreshGeminiAppUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    return (
      parsed.hostname === "gemini.google.com" &&
      /^\/(?:u\/\d+\/)?app\/?$/.test(parsed.pathname)
    );
  } catch {
    return false;
  }
}

function isGeminiConversationUrl(rawUrl) {
  return /^https:\/\/gemini\.google\.com\/(?:u\/\d+\/)?app\/[A-Za-z0-9_-]{6,128}/.test(
    String(rawUrl || ""),
  );
}

function stripUrlSuffix(rawUrl) {
  return String(rawUrl || "").split("#")[0].split("?")[0].replace(/\/+$/, "");
}

async function tryClaimExistingPage(page, predicateScript = "true") {
  const client = new CdpClient(page.webSocketDebuggerUrl);
  try {
    await client.connect(1500);
    await client.send("Page.enable");
    await client.send("Network.enable");
    await client.send("Runtime.enable");
    const claimed = await client.evaluate(
      `(() => {
        if (window.__anticxBusy) return false;
        if (!(${predicateScript})) return false;
        window.__anticxBusy = true;
        return true;
      })()`,
      { timeoutMs: 1500 },
    );
    if (!claimed) {
      client.close();
      return null;
    }
    return { client, target: page };
  } catch {
    client.close();
    return null;
  }
}

async function acquireSessionTab(cdpBaseUrl, { headful, conversationUrl }) {
  // Never disturb existing visible tabs in a user's open login window.
  if (!headful) {
    const pages = await listCdpPages(cdpBaseUrl);

    if (conversationUrl) {
      const wanted = stripUrlSuffix(conversationUrl);
      const matching = pages.find((p) => stripUrlSuffix(p.url) === wanted);
      if (matching) {
        const claimed = await tryClaimExistingPage(matching);
        if (claimed) {
          return {
            ...claimed,
            createdNew: false,
            alreadyAtConversation: true,
            alreadyHydratedFresh: false,
          };
        }
      }
    } else {
      // 1. Prefer an already pre-warmed fresh https://gemini.google.com/app tab.
      for (const page of pages) {
        if (!isFreshGeminiAppUrl(page.url)) continue;
        const claimed = await tryClaimExistingPage(
          page,
          `location.hostname === "gemini.google.com" && /^\\/(?:u\\/\\d+\\/)?app\\/?$/.test(location.pathname)`,
        );
        if (claimed) {
          return {
            ...claimed,
            createdNew: false,
            alreadyAtConversation: false,
            alreadyHydratedFresh: true,
          };
        }
      }
    }

    // 2. Reuse an idle about:blank tab if present.
    const blank = pages.find((p) => p.url === "about:blank" || !p.url);
    if (blank) {
      const claimed = await tryClaimExistingPage(blank);
      if (claimed) {
        return {
          ...claimed,
          createdNew: false,
          alreadyAtConversation: false,
          alreadyHydratedFresh: false,
        };
      }
    }
  }

  const target = await createBlankTargetPage(cdpBaseUrl);
  const client = new CdpClient(target.webSocketDebuggerUrl);
  await client.connect(8000);
  await client.send("Page.enable");
  await client.send("Network.enable");
  await client.send("Runtime.enable");
  try {
    await client.evaluate("window.__anticxBusy = true;", { timeoutMs: 1500 });
  } catch {
    // ignore
  }
  return {
    client,
    target,
    createdNew: true,
    alreadyAtConversation: false,
    alreadyHydratedFresh: false,
  };
}

async function maintainWarmTabs(cdpBaseUrl, cleanUa, excludeTargetId = null) {
  try {
    const pages = (await listCdpPages(cdpBaseUrl, 1500)).filter(
      (p) => !excludeTargetId || p.id !== excludeTargetId,
    );
    const freshTabs = [];
    const convTabs = [];
    const blankTabs = [];

    for (const p of pages) {
      if (isFreshGeminiAppUrl(p.url)) {
        freshTabs.push(p);
      } else if (isGeminiConversationUrl(p.url)) {
        convTabs.push(p);
      } else if (p.url === "about:blank" || !p.url) {
        blankTabs.push(p);
      }
    }

    // Keep at most 1 pre-warmed fresh /app tab; if none exists, pre-warm one in background.
    let hasFresh = freshTabs.length > 0;
    if (!hasFresh) {
      const reuseBlank = blankTabs.shift();
      const target = reuseBlank || (await createBlankTargetPage(cdpBaseUrl));
      const warmClient = new CdpClient(target.webSocketDebuggerUrl);
      try {
        await warmClient.connect(1500);
        await warmClient.send("Page.enable");
        if (cleanUa) {
          await warmClient.send("Network.enable");
          await warmClient.send("Network.setUserAgentOverride", { userAgent: cleanUa });
        }
        await warmClient.send("Page.navigate", { url: DEFAULT_GEMINI_URL }, 3000);
        hasFresh = true;
      } catch {
        // best effort background pre-warm
      } finally {
        warmClient.close();
      }
    }

    // Close extra fresh tabs, leftover blank tabs, and older conversation tabs beyond cap.
    for (const extra of freshTabs.slice(1)) {
      await closeTargetPage(cdpBaseUrl, extra.id);
    }
    if (hasFresh) {
      for (const extraBlank of blankTabs) {
        await closeTargetPage(cdpBaseUrl, extraBlank.id);
      }
    }
    if (convTabs.length > MAX_WARM_CONVERSATION_TABS) {
      for (const oldConv of convTabs.slice(0, convTabs.length - MAX_WARM_CONVERSATION_TABS)) {
        await closeTargetPage(cdpBaseUrl, oldConv.id);
      }
    }
  } catch {
    // ignore background warm maintenance errors
  }
}

function spawnWatchdog(port, chromePid) {
  try {
    const child = spawn(
      process.execPath,
      [SCRIPT_PATH, "watchdog", "--port", String(port), "--chrome-pid", String(chromePid || 0)],
      {
        detached: true,
        stdio: "ignore",
        windowsHide: true,
      },
    );
    child.unref();
  } catch {
    // non-fatal
  }
}

async function runWatchdog(opts) {
  const port = opts.port;
  if (!port) return 0;
  const cdpBaseUrl = `http://127.0.0.1:${port}`;
  const idleTtlMs = Math.max(
    1000,
    Number.parseInt(process.env.ANTICX_GEMINI_WEB_IDLE_MS || "", 10) || DEFAULT_IDLE_TTL_MS,
  );
  const checkIntervalMs = Math.min(10000, Math.max(400, Math.floor(idleTtlMs / 3)));
  const startedAt = Date.now();

  while (true) {
    await delay(checkIntervalMs);
    const versionInfo = await probeCdpBaseUrl(cdpBaseUrl, 1200);
    const ep = readJsonSafe(endpointFilePath());
    if (ep?.cdp_url && (ep.cdp_url !== cdpBaseUrl ||
        (opts.chromePid && ep.pid && Number(ep.pid) !== opts.chromePid))) return 0;
    const pid = opts.chromePid || Number(ep?.pid) || null;
    if (!versionInfo) {
      if (isPidAlive(pid)) continue;
      if (ep?.cdp_url === cdpBaseUrl) {
        unlinkSafe(endpointFilePath());
      }
      return 0;
    }

    const live = {
      cdpBaseUrl,
      port,
      pid,
      headful: false,
      versionInfo,
    };

    if ((!isAutoOrchestrationEnabled() || !isGeminiWebOffloadEnabled()) && !readToggle("gemini-background-quota")) {
      await closeBrowserGracefully(live);
      return 0;
    }

    if (!ep) {
      const native = await readNativeChromeEndpoint();
      if (native?.cdpBaseUrl === cdpBaseUrl) rememberBrowser(live);
      continue;
    }

    const activeReqs = Number(ep?.active_requests || 0);
    const lastActive = Number(ep?.last_active_at || startedAt);
    if (activeReqs <= 0 && Date.now() - lastActive >= idleTtlMs) {
      await closeBrowserGracefully(live);
      return 0;
    }
  }
}

const PAGE_INSPECT_SCRIPT = `(() => {
  const href = String(location.href || "");
  const title = String(document.title || "");
  const bodyText = String(document.body?.innerText || "");

  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const inputSelectors = [
    'rich-textarea .ql-editor[contenteditable="true"]',
    'div.ql-editor[contenteditable="true"]',
    'div[contenteditable="true"][role="textbox"]',
    'div[contenteditable="true"][aria-label*="Gemini"]',
    'div[contenteditable="true"][aria-label*="prompt"]',
    'div[contenteditable="true"][aria-label*="提示"]',
    'textarea[aria-label*="Gemini"]',
    'textarea[placeholder]',
    'textarea'
  ];
  let inputEl = null;
  for (const sel of inputSelectors) {
    const candidate = document.querySelector(sel);
    if (candidate && isVisible(candidate)) {
      inputEl = candidate;
      break;
    }
  }

  const lowerHref = href.toLowerCase();
  const hasCaptcha = Boolean(
    document.querySelector('iframe[src*="recaptcha"], iframe[src*="turnstile"], #captcha-form, [id*="captcha"]')
  );
  const authBlocked =
    lowerHref.includes("accounts.google.com") ||
    lowerHref.includes("/signin") ||
    lowerHref.includes("sorry/index") ||
    hasCaptcha ||
    (!inputEl && /(sign in to gemini|choose an account|登录|verify you are human|确认您不是机器人)/i.test(bodyText.slice(0, 1500)));

  const responseSelectors = [
    "section[data-test-id='model-response']",
    "section[data-testid='model-response']",
    "[data-test-id='model-response']",
    "[data-testid='model-response']",
    "section[aria-label='Gemini']",
    "model-response .markdown",
    "model-response message-content",
    "model-response",
    "message-content.model-response-text",
    "[data-message-author-role='model']",
    ".model-response-text",
    ".response-content .markdown"
  ];
  const extractNodeInfo = (el) => {
    const raw = (el.innerText || "").trim();
    const thoughtEl = el.querySelector(
      "[data-testid='chat-thought-card'], [data-test-id='chat-thought-card']"
    );
    const thoughtRaw = thoughtEl ? (thoughtEl.innerText || "").trim() : "";
    if (!raw) return { text: "", thought: thoughtRaw };
    let cleaned = raw;
    const bar = el.querySelector(
      "[data-testid='chat-response-action-bar'], [data-test-id='chat-response-action-bar'], [data-testid*='action-bar']"
    );
    const barText = bar ? (bar.innerText || "").trim() : "";
    if (barText && cleaned.endsWith(barText)) {
      cleaned = cleaned.slice(0, cleaned.length - barText.length).trim();
    }
    if (thoughtRaw && cleaned.startsWith(thoughtRaw)) {
      cleaned = cleaned.slice(thoughtRaw.length).trim();
    }
    return { text: cleaned, thought: thoughtRaw };
  };

  let responseNodes = [];
  for (const sel of responseSelectors) {
    const found = Array.from(document.querySelectorAll(sel)).filter((el) => {
      const info = extractNodeInfo(el);
      return info.text.length > 0 || info.thought.length > 0;
    });
    if (found.length > 0) {
      responseNodes = found;
      break;
    }
  }

  const parsedNodes = responseNodes.map((el) => extractNodeInfo(el));
  const lastNode = responseNodes.length ? responseNodes[responseNodes.length - 1] : null;
  const lastParsed = parsedNodes.length ? parsedNodes[parsedNodes.length - 1] : { text: "", thought: "" };
  const hasActionBar = Boolean(
    lastNode?.querySelector(
      "[data-testid='chat-response-action-bar'], [data-test-id='chat-response-action-bar'], [data-testid='response-copy-button'], [data-test-id='response-copy-button']"
    )
  );
  const stopBtn = document.querySelector(
    'button[aria-label*="Stop"], button[aria-label*="停止"], button[data-test-id*="stop"], button[data-testid*="stop"]'
  );
  const generating = Boolean(
    (stopBtn && isVisible(stopBtn)) ||
    document.querySelector('model-response[aria-busy="true"], [aria-busy="true"].response-container, .loading-indicator')
  );
  const modeBtn = document.querySelector(
    "[data-test-id='bard-mode-menu-button'], [data-testid='bard-mode-menu-button']"
  );
  const currentModeLabel = modeBtn ? (modeBtn.innerText || "").trim() : "";
  const tempBtn = document.querySelector(
    "button[data-testid='temp-chat-button'], button[data-test-id='temp-chat-button'], button[aria-label*='临时对话'], button[aria-label*='Temporary chat']"
  );
  const tempAria = tempBtn ? String(tempBtn.getAttribute("aria-label") || "") : "";
  const tempChatActive = Boolean(
    tempBtn && (
      tempBtn.getAttribute("aria-pressed") === "true" ||
      /关闭临时|close temporary|exit temporary/i.test(tempAria)
    )
  );

  return {
    readyState: document.readyState,
    href,
    title,
    hasInput: Boolean(inputEl),
    authBlocked,
    hasCaptcha,
    responseCount: parsedNodes.length,
    lastResponse: lastParsed.text,
    thoughtText: lastParsed.thought,
    generating,
    hasActionBar,
    currentModeLabel,
    hasTempChatButton: Boolean(tempBtn),
    tempChatActive
  };
})()`;

function buildFastPasteScript(promptText) {
  return `((text) => {
    const isVisible = (el) => {
      if (!el) return false;
      const style = window.getComputedStyle(el);
      if (!style || style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };
    const selectors = [
      'rich-textarea .ql-editor[contenteditable="true"]',
      'div.ql-editor[contenteditable="true"]',
      'div[contenteditable="true"][role="textbox"]',
      'div[contenteditable="true"][aria-label*="Gemini"]',
      'div[contenteditable="true"][aria-label*="prompt"]',
      'div[contenteditable="true"][aria-label*="提示"]',
      'textarea[aria-label*="Gemini"]',
      'textarea[placeholder]',
      'textarea'
    ];
    let el = null;
    for (const sel of selectors) {
      const candidate = document.querySelector(sel);
      if (candidate && isVisible(candidate)) {
        el = candidate;
        break;
      }
    }
    if (!el) return { ok: false, method: "missing", length: 0 };

    el.focus();
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      el.value = text;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { ok: el.value.length > 0, method: "value", length: el.value.length };
    }

    // Clear existing content cleanly before pasting.
    const existing = (el.innerText || "").trim();
    if (existing.length > 0) {
      try {
        const sel = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(el);
        sel?.removeAllRanges();
        sel?.addRange(range);
        document.execCommand("delete", false);
      } catch {
        el.textContent = "";
      }
    }

    // 1. Primary path: synthetic ClipboardEvent('paste') + DataTransfer (preserves multi-line indentation in <5ms).
    try {
      const dt = new DataTransfer();
      dt.setData("text/plain", text);
      const pasteEvent = new ClipboardEvent("paste", {
        bubbles: true,
        cancelable: true,
        clipboardData: dt
      });
      el.dispatchEvent(pasteEvent);
      const afterPasteLen = (el.innerText || "").trim().length;
      if (afterPasteLen > 0) {
        return { ok: true, method: "paste", length: afterPasteLen };
      }
    } catch {
      // fall through to execCommand
    }

    // 2. Secondary in-page path: execCommand('insertText').
    try {
      if (document.execCommand("insertText", false, text)) {
        const afterExecLen = (el.innerText || "").trim().length;
        if (afterExecLen > 0) {
          return { ok: true, method: "execCommand", length: afterExecLen };
        }
      }
    } catch {
      // fall through to CDP Input.insertText
    }

    return { ok: false, method: "need_cdp_insert", length: 0 };
  })(${JSON.stringify(promptText)})`;
}

function buildFallbackFillScript(promptText) {
  return `((text) => {
    const isVisible = (el) => {
      if (!el) return false;
      const style = window.getComputedStyle(el);
      return style && style.display !== "none" && style.visibility !== "hidden" && el.getBoundingClientRect().width > 0;
    };
    const selectors = [
      'rich-textarea .ql-editor[contenteditable="true"]',
      'div.ql-editor[contenteditable="true"]',
      'div[contenteditable="true"][role="textbox"]',
      'textarea[placeholder]',
      'textarea'
    ];
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (!el || !isVisible(el)) continue;
      el.focus();
      if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
        el.value = text;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return { ok: true, length: el.value.length };
      }
      el.textContent = text;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      return { ok: true, length: (el.innerText || "").length };
    }
    return { ok: false, length: 0 };
  })(${JSON.stringify(promptText)})`;
}

const CLICK_SEND_SCRIPT = `(() => {
  const isVisible = (el) => {
    if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const sendSelectors = [
    'button.send-button',
    'button[aria-label*="Send message"]',
    'button[aria-label*="Send"]',
    'button[aria-label*="发送"]',
    'button[data-test-id*="send"]',
    'button[data-testid*="send"]',
    'button[type="submit"]'
  ];
  for (const sel of sendSelectors) {
    const btn = document.querySelector(sel);
    if (btn && isVisible(btn)) {
      btn.click();
      return { clicked: true, selector: sel };
    }
  }
  return { clicked: false };
})()`;

const CLICK_STOP_SCRIPT = `(() => {
  const btn = document.querySelector(
    'button[aria-label*="Stop"], button[aria-label*="停止"], button[data-test-id*="stop"], button[data-testid*="stop"]'
  );
  if (btn && !btn.disabled) {
    btn.click();
    return true;
  }
  return false;
})()`;

async function ensureTemporaryChatMode(client, pageState) {
  if (pageState?.tempChatActive) return true;

  const findAndClick = async () =>
    await client.evaluate(`(() => {
      const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (!style || style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) {
          return false;
        }
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      };
      const selectors = [
        "button[data-testid='temp-chat-button']",
        "button[data-test-id='temp-chat-button']",
        "button[aria-label*='临时对话']",
        "button[aria-label*='Temporary chat']"
      ];
      let btn = null;
      for (const sel of selectors) {
        const candidate = document.querySelector(sel);
        if (candidate) {
          btn = candidate;
          break;
        }
      }
      if (!btn) return { found: false, active: false };
      const aria = String(btn.getAttribute("aria-label") || "");
      const active =
        btn.getAttribute("aria-pressed") === "true" ||
        /关闭临时|close temporary|exit temporary/i.test(aria);
      if (active) return { found: true, active: true };
      if (!isVisible(btn)) {
        const menuBtn = document.querySelector(
          "button[data-testid='side-nav-menu-button'], button[data-test-id='side-nav-menu-button'], button[aria-label*='主菜单'], button[aria-label*='Main menu']"
        );
        if (menuBtn) menuBtn.click();
        return { found: true, active: false, openedMenu: true };
      }
      btn.click();
      return { found: true, active: false, clicked: true };
    })()`);

  let clicked = false;
  let openedMenu = false;
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    const res = await findAndClick();
    if (res?.active) {
      await delay(60);
      return true;
    }
    if (res?.openedMenu && !openedMenu) {
      openedMenu = true;
      await delay(220);
      continue;
    }
    if (res?.clicked) {
      clicked = true;
      break;
    }
    await delay(120);
  }

  if (!clicked) return false;

  const confirmDeadline = Date.now() + 2500;
  while (Date.now() < confirmDeadline) {
    await delay(70);
    const check = await client.evaluate(`(() => {
      const btn = document.querySelector(
        "button[data-testid='temp-chat-button'], button[data-test-id='temp-chat-button'], button[aria-label*='临时对话'], button[aria-label*='Temporary chat']"
      );
      if (!btn) return false;
      const aria = String(btn.getAttribute("aria-label") || "");
      return (
        btn.getAttribute("aria-pressed") === "true" ||
        /关闭临时|close temporary|exit temporary/i.test(aria)
      );
    })()`);
    if (check) {
      await delay(60);
      return true;
    }
  }
  return false;
}

function modeMatchesLabel(currentLabel, desiredMode) {
  const label = String(currentLabel || "").trim().toLowerCase();
  const want = String(desiredMode || "auto").trim().toLowerCase();
  if (!label) return want === "auto" || want === "自动";
  if (want === "auto" || want === "自动") {
    return label.includes("自动") || label.includes("auto");
  }
  return label.includes(want);
}

async function ensureDesiredMode(client, desiredMode, currentLabel) {
  const want = String(desiredMode || "").trim().toLowerCase();
  if (!want || want === "gemini-web") return;
  if (modeMatchesLabel(currentLabel, want)) return;

  const opened = await client.evaluate(`(() => {
    const btn = document.querySelector("[data-test-id='bard-mode-menu-button'], [data-testid='bard-mode-menu-button']");
    if (!btn) return false;
    btn.click();
    return true;
  })()`);
  if (!opened) return;

  const menuDeadline = Date.now() + 700;
  while (Date.now() < menuDeadline) {
    await delay(55);
    const picked = await client.evaluate(`((wantMode) => {
      const items = Array.from(document.querySelectorAll("[role='menuitemradio']"));
      if (!items.length) return { ready: false, clicked: false };
      const match = items.find((el) => {
        const t = (el.innerText || "").toLowerCase();
        if (wantMode === "auto" || wantMode === "自动") return t.includes("自动") || t.includes("auto");
        return t.includes(wantMode);
      });
      if (match) {
        match.click();
        return { ready: true, clicked: true };
      }
      document.body.click();
      return { ready: true, clicked: false };
    })(${JSON.stringify(want)})`);
    if (picked?.ready) {
      await delay(75);
      return;
    }
  }
}

function summarizeThoughtHeadline(rawThought) {
  const lines = String(rawThought || "")
    .split(/\r?\n/)
    .map((ln) => ln.trim())
    .filter(Boolean);
  if (!lines.length) return "";
  const latest = lines[lines.length - 1];
  return latest.length > 96 ? `${latest.slice(0, 95)}…` : latest;
}

function commonPrefixLength(a, b) {
  const max = Math.min(a.length, b.length);
  let i = 0;
  while (i < max && a.charCodeAt(i) === b.charCodeAt(i)) {
    i += 1;
  }
  return i;
}

async function injectPromptAndSend(client, prompt) {
  const pasteRes = await client.evaluate(buildFastPasteScript(prompt));
  if (!pasteRes?.ok) {
    let inserted = false;
    try {
      await client.send("Input.insertText", { text: prompt });
      inserted = true;
    } catch {
      inserted = false;
    }
    if (!inserted) {
      const filled = await client.evaluate(buildFallbackFillScript(prompt));
      if (!filled?.ok) {
        throw new Error("无法向 Gemini 网页输入框写入问题内容。");
      }
    }
  }

  let clicked = false;
  for (let attempt = 0; attempt < 10; attempt += 1) {
    const sent = await client.evaluate(CLICK_SEND_SCRIPT);
    if (sent?.clicked) {
      clicked = true;
      break;
    }
    await delay(40);
  }

  if (!clicked) {
    await client.send("Input.dispatchKeyEvent", {
      type: "keyDown",
      key: "Enter",
      code: "Enter",
      windowsVirtualKeyCode: 13,
    });
    await client.send("Input.dispatchKeyEvent", {
      type: "keyUp",
      key: "Enter",
      code: "Enter",
      windowsVirtualKeyCode: 13,
    });
  }
}

async function launchLoginWindow(opts) {
  const browser = findChromeBinary();
  if (!browser) {
    process.stderr.write("找不到本机 Chrome / Chromium 浏览器，可设置 ANTICX_GEMINI_WEB_BROWSER 指定路径。\n");
    return 1;
  }
  const dir = profileDir();
  mkdirSync(dir, { recursive: true });

  const live = await discoverLiveEndpoint();
  if (live) {
    if (!live.headful) {
      // Stop the warm headless browser first so SingletonLock is cleanly released.
      await closeBrowserGracefully(live);
    } else {
      // Reuse the already-running headful login browser by opening/focusing a Gemini tab!
      try {
        const target = await createBlankTargetPage(live.cdpBaseUrl);
        const client = new CdpClient(target.webSocketDebuggerUrl);
        try {
          await client.connect(3000);
          await client.send("Page.enable");
          await client.send("Page.navigate", { url: opts.url });
          await client.send("Page.bringToFront");
        } finally {
          client.close();
        }
        process.stdout.write(
          `${JSON.stringify({
            ok: true,
            action: "login",
            reused_existing: true,
            cdp_url: live.cdpBaseUrl,
            profile_dir: dir,
            url: opts.url,
            message: "已在现有专用 Gemini 登录窗口打开页面。完成登录后关闭窗口，后续任务将自动切换为后台无头运行。",
          })}\n`,
        );
        return 0;
      } catch {
        await closeBrowserGracefully(live);
      }
    }
  }

  cleanStaleSingletonLock(dir);
  const child = spawn(
    browser,
    [
      "--remote-debugging-port=0",
      "--remote-debugging-address=127.0.0.1",
      `--user-data-dir=${dir}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--new-window",
      opts.url,
    ],
    {
      detached: true,
      stdio: "ignore",
    },
  );
  child.unref();

  let endpoint;
  try {
    endpoint = await waitForCdpEndpoint(readNativeChromeEndpoint, 5000, child);
    normalizeCleanUserAgent(endpoint.versionInfo["User-Agent"]);
    rememberBrowser({ ...endpoint, pid: endpoint.pid || child.pid });
  } catch {
    // Chrome can take longer on its first launch. Discovery will read its port once it is ready.
  }

  process.stdout.write(
    `${JSON.stringify({
      ok: true,
      action: "login",
      browser,
      cdp_url: endpoint?.cdpBaseUrl || null,
      pid: child.pid || null,
      profile_dir: dir,
      url: opts.url,
      message: "已打开专用 Gemini 登录窗口（支持共享调试端口，即使忘记退出窗口也不会发生锁冲突）。",
    })}\n`,
  );
  return 0;
}

async function stopManagedBrowser(opts) {
  const live = await discoverLiveEndpoint();
  if (!live) {
    process.stdout.write(`${JSON.stringify({ ok: true, stopped: false, reason: "not_running" })}\n`);
    return 0;
  }
  if (opts.headlessOnly && live.headful) {
    process.stdout.write(`${JSON.stringify({ ok: true, stopped: false, reason: "headful_login_active" })}\n`);
    return 0;
  }
  await closeBrowserGracefully(live);
  process.stdout.write(`${JSON.stringify({ ok: true, stopped: true, port: live.port, headful: live.headful })}\n`);
  return 0;
}

async function printStatus() {
  const dir = profileDir();
  const browser = findChromeBinary();
  const live = await discoverLiveEndpoint();
  const pages = live ? await listCdpPages(live.cdpBaseUrl, 1000) : [];
  const payload = {
    auto_orchestration_enabled: isAutoOrchestrationEnabled(),
    gemini_web_offload_enabled: isGeminiWebOffloadEnabled(),
    configured_model: readConfiguredWebModel(),
    browser_path: browser,
    profile_dir: dir,
    profile_initialized: existsSync(join(dir, "Default")) || existsSync(join(dir, "Local State")),
    warm_daemon_active: Boolean(live && !live.headful),
    active_endpoint: live
      ? {
          cdp_url: live.cdpBaseUrl,
          port: live.port,
          pid: live.pid,
          headful: live.headful,
          open_tabs: pages.length,
          has_prewarmed_tab: pages.some((p) => isFreshGeminiAppUrl(p.url)),
        }
      : null,
  };
  process.stdout.write(`${JSON.stringify(payload, null, 2)}\n`);
  return 0;
}

async function ensureBrowserSession(opts, deadline) {
  if (opts.cdpUrl) {
    const cdpBaseUrl = opts.cdpUrl.replace(/\/+$/, "");
    const versionInfo = await waitForCdpEndpoint(
      () => probeCdpBaseUrl(cdpBaseUrl, 1000),
      Math.min(12000, Math.max(3000, deadline - Date.now())),
    );
    return {
      cdpBaseUrl,
      versionInfo,
      headful: true,
      keepAlive: false,
      reusedWarm: true,
      ownedProc: null,
    };
  }

  let live = await discoverLiveEndpoint(opts.quotaOnly);
  if (live) {
    if (opts.headful && !live.headful) {
      await closeBrowserGracefully(live);
      live = null;
    } else if (!opts.headful && live.headful) {
      // If the user already closed all visible login windows on macOS (0 tabs left),
      // silently retire the lingering headful process and switch to warm headless!
      const pages = await listCdpPages(live.cdpBaseUrl, 1200);
      if (pages.length === 0) {
        await closeBrowserGracefully(live);
        live = null;
      } else {
        if (opts.quotaOnly) return null;
        return {
          cdpBaseUrl: live.cdpBaseUrl,
          versionInfo: live.versionInfo,
          headful: true,
          keepAlive: true,
          reusedWarm: true,
          ownedProc: null,
        };
      }
    } else {
      return {
        cdpBaseUrl: live.cdpBaseUrl,
        versionInfo: live.versionInfo,
        headful: live.headful,
        keepAlive: true,
        reusedWarm: true,
        ownedProc: null,
      };
    }
  }

  const browser = findChromeBinary();
  if (!browser) {
    throw new Error("找不到本机 Chrome / Chromium 浏览器，请安装 Chrome 或设置 ANTICX_GEMINI_WEB_BROWSER。");
  }
  const dir = profileDir();
  mkdirSync(dir, { recursive: true });
  cleanStaleSingletonLock(dir);

  const keepAlive = !opts.noKeepAlive && !opts.headful;

  const chromeArgs = [
    // Chrome writes DevToolsActivePort only with this flag set to zero.
    "--remote-debugging-port=0",
    "--remote-debugging-address=127.0.0.1",
    `--user-data-dir=${dir}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-sync",
    "--disable-extensions",
    "--disable-popup-blocking",
    "--disable-notifications",
    "--mute-audio",
    "--hide-crash-restore-bubble",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--window-size=1280,900",
  ];
  if (!opts.headful) {
    // Keep the browser-level UA intact so recovery can identify headless Chrome.
    // Gemini task tabs apply their existing UA override before navigation.
    chromeArgs.push("--headless=new", "--no-startup-window");
  }
  chromeArgs.push("about:blank");

  const chromeProc = spawn(browser, chromeArgs, {
    detached: keepAlive,
    stdio: "ignore",
    windowsHide: true,
  });
  if (keepAlive) {
    chromeProc.unref();
  }

  const endpoint = await waitForCdpEndpoint(
    readNativeChromeEndpoint,
    Math.min(18000, Math.max(5000, deadline - Date.now())),
    chromeProc,
  );
  const ownsBrowser = chromeProc.exitCode === null && (!endpoint.pid || endpoint.pid === chromeProc.pid);
  if (opts.quotaOnly && endpoint.headful) return null;
  normalizeCleanUserAgent(endpoint.versionInfo["User-Agent"]);

  if (keepAlive) {
    rememberBrowser({ ...endpoint, pid: endpoint.pid || (ownsBrowser ? chromeProc.pid : null) });
    if (ownsBrowser && !endpoint.headful) spawnWatchdog(endpoint.port, chromeProc.pid || 0);
  }

  return {
    ...endpoint,
    keepAlive: keepAlive || !ownsBrowser,
    reusedWarm: !ownsBrowser,
    ownedProc: !keepAlive && ownsBrowser ? chromeProc : null,
  };
}

function inspectUsagePage() {
  if (location.hostname === "accounts.google.com") return { status: "login" };
  if (location.origin !== "https://gemini.google.com" || !/^\/(?:u\/\d+\/)?usage\/?$/.test(location.pathname)) return null;
  const account = document.querySelector('a[href*="accounts.google.com/SignOutOptions"]');
  const signIn = document.querySelector('a[href*="accounts.google.com/ServiceLogin"]');
  if (!account && signIn) return { status: "login" };
  if (!account) return null;

  const usage = [...document.querySelectorAll("ul[aria-label]")].find((list) => {
    const text = list.innerText;
    return list.getClientRects().length > 0 && /\d\s*[%％]/.test(text) &&
      /current usage|weekly limit|当前用量|目前用量|每[周週](?:限[额額制]|上限)/i.test(text);
  });
  if (!usage) return null;
  const update = usage.parentElement.innerText.split("\n").find((line) => /updated|更新/i.test(line));
  if (!update) return null;
  return { status: "ok", text: `${update}\n${usage.innerText}`.slice(0, 4096) };
}

async function runQuota(opts) {
  const reply = (result) => process.stdout.write(`${JSON.stringify(result)}\n`);
  if (typeof WebSocket !== "function") {
    reply({ status: "node_version" });
    return 0;
  }
  if (!existsSync(join(profileDir(), "Local State"))) {
    reply({ status: "login" });
    return 0;
  }
  const deadline = Date.now() + Math.min(opts.timeout, 25) * 1000;
  let session, target, client;
  try {
    session = await ensureBrowserSession({ headful: false, noKeepAlive: false, quotaOnly: true }, deadline);
    if (!session || session.headful) {
      reply({ status: "close_login_window" });
      return 0;
    }
    updateEndpointActivity(1, session.cdpBaseUrl);
    target = await createBlankTargetPage(session.cdpBaseUrl);
    client = new CdpClient(target.webSocketDebuggerUrl);
    await client.connect(3000);
    await client.send("Page.navigate", { url: GEMINI_USAGE_URL }, 4000);
    while (Date.now() < deadline) {
      const { result } = await client.send("Runtime.evaluate", {
        expression: `(${inspectUsagePage.toString()})()`, returnByValue: true,
      }, 1500);
      if (result?.value) {
        reply(result.value);
        return 0;
      }
      await delay(350);
    }
    reply({ status: "unavailable" });
  } catch {
    reply({ status: "unavailable" });
  } finally {
    client?.close();
    if (target) await closeTargetPage(session.cdpBaseUrl, target.id);
    if (session && !session.headful) updateEndpointActivity(-1, session.cdpBaseUrl);
  }
  return 0;
}

async function runAsk(opts) {
  if (!isAutoOrchestrationEnabled()) {
    process.stderr.write("AI 额度中的「自动编排」开关未打开，已忽略 Gemini 网页调用。\n");
    return 2;
  }
  if (!isGeminiWebOffloadEnabled()) {
    process.stderr.write("AI 额度中的「Gemini 网页卸载」开关未打开，已忽略 Gemini 网页调用。\n");
    return 2;
  }

  let prompt = opts.prompt;
  if (opts.promptFile) {
    prompt = readFileSync(opts.promptFile, "utf8");
  } else if (prompt === null || prompt === "-") {
    prompt = await readStdin();
  }
  prompt = String(prompt || "").trim();
  if (!prompt) {
    process.stderr.write("缺少要发送给 Gemini 网页的问题文本。\n");
    return 1;
  }

  const fallbackPrompt = opts.fallbackPromptFile
    ? String(readFileSync(opts.fallbackPromptFile, "utf8") || "").trim()
    : "";

  const deadline = Date.now() + opts.timeout * 1000;
  let session = null;
  let client = null;
  let activeTargetId = null;
  let shouldCloseTabOnExit = false;
  let cleanUa = "";
  let succeeded = false;
  let aborted = false;
  let trackedActivity = false;

  const cleanup = async () => {
    if (client) {
      if (aborted) {
        try {
          await client.evaluate(CLICK_STOP_SCRIPT, { timeoutMs: 600 });
        } catch {
          // ignore
        }
      }
      if (!shouldCloseTabOnExit && session?.keepAlive && !session?.headful) {
        try {
          await client.evaluate("window.__anticxBusy = false;", { timeoutMs: 600 });
        } catch {
          // ignore
        }
      }
      client.close();
      client = null;
    }

    let closedTargetId = null;
    if (shouldCloseTabOnExit && activeTargetId && session?.cdpBaseUrl) {
      closedTargetId = activeTargetId;
      await closeTargetPage(session.cdpBaseUrl, activeTargetId);
      activeTargetId = null;
    }
    if (succeeded && session?.keepAlive && !session?.headful && session?.cdpBaseUrl) {
      await maintainWarmTabs(session.cdpBaseUrl, cleanUa, closedTargetId);
    }

    if (trackedActivity) {
      updateEndpointActivity(-1, session.cdpBaseUrl);
      trackedActivity = false;
    }

    const ownedProc = session?.ownedProc;
    if (ownedProc && ownedProc.exitCode === null) {
      try {
        ownedProc.kill("SIGTERM");
      } catch {
        // ignore
      }
      await delay(200);
      if (ownedProc.exitCode === null) {
        try {
          ownedProc.kill("SIGKILL");
        } catch {
          // ignore
        }
      }
    }
  };

  const onSignal = () => {
    aborted = true;
    shouldCloseTabOnExit = true;
    void cleanup().finally(() => process.exit(130));
  };
  process.on("SIGTERM", onSignal);
  process.on("SIGINT", onSignal);

  try {
    session = await ensureBrowserSession(opts, deadline);
    if (session.keepAlive) {
      updateEndpointActivity(1, session.cdpBaseUrl);
      trackedActivity = true;
    }

    emitEvent({
      event: "init",
      status: "starting",
      warm: session.reusedWarm,
      message: session.reusedWarm
        ? "已复用常驻无头通道，正在秒级连接 Gemini 网页…"
        : opts.headful
          ? "正在启动可见 Chrome 连接 Gemini 网页…"
          : "正在初始化后台无头常驻 Gemini 网页通道…",
    });

    cleanUa = normalizeCleanUserAgent(session.versionInfo?.["User-Agent"]) || readCachedCleanUserAgent();
    const useTemporaryChat = Boolean(opts.temporaryChat);
    const wantConversationUrl =
      !useTemporaryChat && isGeminiConversationUrl(opts.conversationUrl)
        ? opts.conversationUrl
        : "";

    const acquired = await acquireSessionTab(session.cdpBaseUrl, {
      headful: session.headful,
      conversationUrl: wantConversationUrl,
    });
    client = acquired.client;
    activeTargetId = acquired.target?.id || null;
    // Close our tab on exit if using temporary chat (no leftover DOM), headful login window, or non-keepalive.
    shouldCloseTabOnExit = useTemporaryChat || session.headful || !session.keepAlive;

    if (cleanUa && String(session.versionInfo?.["User-Agent"] || "").includes("HeadlessChrome/")) {
      await client.send("Network.setUserAgentOverride", { userAgent: cleanUa });
    }

    let needNavigate = true;
    let pageState = null;

    if (acquired.alreadyAtConversation || acquired.alreadyHydratedFresh) {
      try {
        pageState = await client.evaluate(PAGE_INSPECT_SCRIPT);
        if (pageState?.hasInput && !pageState?.authBlocked && !pageState?.generating) {
          if (acquired.alreadyAtConversation && Number(pageState.responseCount || 0) > 0) {
            needNavigate = false;
          } else if (acquired.alreadyHydratedFresh && Number(pageState.responseCount || 0) === 0) {
            needNavigate = false;
          }
        }
      } catch {
        pageState = null;
      }
    }

    if (needNavigate) {
      const targetUrl = wantConversationUrl || opts.url;
      await client.send("Page.navigate", { url: targetUrl });
      pageState = null;
    }

    const loadDeadline = Math.min(deadline, Date.now() + 25000);
    while (Date.now() < loadDeadline && !aborted) {
      if (!pageState) {
        try {
          pageState = await client.evaluate(PAGE_INSPECT_SCRIPT);
        } catch {
          pageState = null;
        }
      }
      if (pageState?.authBlocked) {
        shouldCloseTabOnExit = true;
        const reason = pageState.hasCaptcha
          ? "Gemini 网页触发人机验证，请先在「AI 额度」点击「登录」完成验证后重试。"
          : "Gemini 网页会话未登录，请先在「AI 额度」点击「登录」完成登录后重试。";
        process.stderr.write(`${reason}\n`);
        return 3;
      }
      if (pageState?.hasInput) {
        break;
      }
      pageState = null;
      await delay(140);
    }

    if (!pageState?.hasInput) {
      shouldCloseTabOnExit = true;
      throw new Error("未在 Gemini 网页找到输入框（页面加载超时或界面结构变化）。");
    }

    if (useTemporaryChat) {
      const tempReady = await ensureTemporaryChatMode(client, pageState);
      if (!tempReady) {
        shouldCloseTabOnExit = true;
        throw new Error("未能开启 Gemini 临时对话模式，已取消发送以避免在 Gemini 留下对话记录。");
      }
      // Refresh mode/response baseline after switching into temporary chat.
      try {
        const refreshed = await client.evaluate(PAGE_INSPECT_SCRIPT);
        if (refreshed?.hasInput) pageState = refreshed;
      } catch {
        // keep prior pageState
      }
    }

    const desiredModel = opts.model || readConfiguredWebModel();
    await ensureDesiredMode(client, desiredModel, pageState.currentModeLabel);

    const baselineCount = Number(pageState.responseCount || 0);
    const baselineLast = String(pageState.lastResponse || "");

    // If follow-up targeted a conversation URL that failed to load prior turns, fall back to full context prompt.
    const effectivePrompt =
      wantConversationUrl && baselineCount === 0 && fallbackPrompt ? fallbackPrompt : prompt;

    await injectPromptAndSend(client, effectivePrompt);

    let emittedSnapshot = "";
    let latestText = "";
    let lastChangeTs = Date.now();
    let lastThoughtHeadline = "";
    let lastThoughtEmitTs = 0;
    let sawResponse = false;
    let finished = false;
    const isThinkingPlaceholder = (text) =>
      /^(?:正在思考|思考中|thinking|just a sec|loading|加载中)[.…\s]*$/i.test(text);

    const flushCandidateDelta = (candidate) => {
      if (!candidate || candidate === latestText) return;
      if (!emittedSnapshot) {
        emitEvent({ event: "delta", text: candidate });
        emittedSnapshot = candidate;
      } else {
        const prefixLen = commonPrefixLength(emittedSnapshot, candidate);
        if (candidate.length > prefixLen) {
          const deltaChunk = candidate.slice(prefixLen).trim();
          if (deltaChunk) {
            emitEvent({ event: "delta", text: deltaChunk });
            emittedSnapshot = candidate;
          }
        }
      }
      latestText = candidate;
      lastChangeTs = Date.now();
    };

    while (Date.now() < deadline && !aborted) {
      await delay(POLL_INTERVAL_MS);
      let snap;
      try {
        snap = await client.evaluate(PAGE_INSPECT_SCRIPT);
      } catch {
        continue;
      }
      if (snap?.authBlocked) {
        shouldCloseTabOnExit = true;
        process.stderr.write("Gemini 网页在生成过程中要求登录或人工验证，已停止。\n");
        return 3;
      }

      const currentCount = Number(snap?.responseCount || 0);
      const candidate = String(snap?.lastResponse || "").trim();
      const thoughtHeadline = summarizeThoughtHeadline(snap?.thoughtText || "");
      const hasNewTurn =
        currentCount > baselineCount ||
        (currentCount > 0 && candidate && candidate !== baselineLast);

      if (hasNewTurn && !sawResponse && (!candidate || isThinkingPlaceholder(candidate))) {
        const headline = thoughtHeadline || candidate;
        if (
          headline &&
          headline !== lastThoughtHeadline &&
          Date.now() - lastThoughtEmitTs >= THOUGHT_THROTTLE_MS
        ) {
          lastThoughtHeadline = headline;
          lastThoughtEmitTs = Date.now();
          emitEvent({ event: "delta", text: `💭 ${headline}` });
        }
      }

      if (hasNewTurn && candidate && !isThinkingPlaceholder(candidate)) {
        sawResponse = true;
        flushCandidateDelta(candidate);
      }

      if (sawResponse && !snap?.generating) {
        if (snap?.hasActionBar) {
          // Confirm final React commit after 120ms without waiting 2.2s.
          await delay(120);
          try {
            const finalSnap = await client.evaluate(PAGE_INSPECT_SCRIPT);
            const finalCandidate = String(finalSnap?.lastResponse || "").trim();
            if (finalCandidate && !isThinkingPlaceholder(finalCandidate)) {
              flushCandidateDelta(finalCandidate);
            }
            if (!finalSnap?.generating) {
              snap = finalSnap;
              finished = true;
              break;
            }
          } catch {
            finished = true;
            break;
          }
        } else if (Date.now() - lastChangeTs >= MIN_STABLE_MS) {
          finished = true;
          break;
        }
      }
    }

    if (aborted) return 130;
    if (!finished && !latestText) {
      shouldCloseTabOnExit = true;
      throw new Error("等待 Gemini 网页回复超时，未收到可读取的回复内容。");
    }
    if (!latestText || isThinkingPlaceholder(latestText)) {
      shouldCloseTabOnExit = true;
      throw new Error("Gemini 网页在超时前仍处于思考状态，未生成最终回复。");
    }

    let finalHref = "";
    if (!useTemporaryChat) {
      try {
        finalHref = String((await client.evaluate("String(location.href || '')")) || "");
      } catch {
        finalHref = "";
      }
    }
    const conversationUrl =
      !useTemporaryChat && isGeminiConversationUrl(finalHref) ? stripUrlSuffix(finalHref) : undefined;

    succeeded = true;
    emitEvent({
      event: "result",
      result: {
        status: "completed",
        response: latestText,
        temporary_chat: useTemporaryChat,
        conversation_url: conversationUrl,
        model: desiredModel || "auto",
      },
    });
    return 0;
  } catch (err) {
    shouldCloseTabOnExit = true;
    process.stderr.write(`${err?.message || String(err)}\n`);
    return 1;
  } finally {
    process.off("SIGTERM", onSignal);
    process.off("SIGINT", onSignal);
    await cleanup();
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.command === "help") {
    process.stdout.write(
      "Usage: gemini_web.mjs [ask|login|quota|status|stop] [--prompt TEXT|-] [--prompt-file FILE] [--conversation-url URL] [--model auto|helium|neon] [--timeout SEC] [--headful] [--no-keepalive] [--cdp-url URL]\n",
    );
    return 0;
  }
  if (opts.command === "login") {
    return await launchLoginWindow(opts);
  }
  if (opts.command === "status") {
    return await printStatus();
  }
  if (opts.command === "quota") {
    return await runQuota(opts);
  }
  if (opts.command === "stop") {
    return await stopManagedBrowser(opts);
  }
  if (opts.command === "watchdog") {
    return await runWatchdog(opts);
  }
  return await runAsk(opts);
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    process.stderr.write(`${err?.message || String(err)}\n`);
    process.exit(1);
  });
