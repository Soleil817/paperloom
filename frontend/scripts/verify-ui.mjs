/**
 * 前端 UI 自动化验收（puppeteer-core + 本机 Edge，无需下载浏览器）。
 *
 * 覆盖：工作台渲染 → 阅读器页面图像/大纲 → Copilot 流式回答与来源卡片。
 * 运行：node scripts/verify-ui.mjs
 */

import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import puppeteer from "puppeteer-core";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
const WEB = process.env.VERIFY_WEB ?? "http://localhost:3000";
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const OUT = join(tmpdir(), "paperloom-verify");

const results = [];
const consoleErrors = [];

function record(name, ok, evidence) {
  results.push({ name, ok, evidence });
  console.log(`${ok ? "PASS" : "FAIL"} | ${name} | ${evidence}`);
}

async function main() {
  mkdirSync(OUT, { recursive: true });
  const papers = await (await fetch(`${API}/api/papers`)).json();
  if (!papers.length) throw new Error("论文库为空，请先调用 import-local");
  const target = papers.find((p) => !p.scanned) ?? papers[0];

  const browser = await puppeteer.launch({
    executablePath: EDGE,
    headless: "new",
    args: ["--no-sandbox", "--disable-gpu", "--window-size=1600,1000"],
  });
  const page = await browser.newPage();
  await page.setViewport({ width: 1600, height: 1000 });
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text().slice(0, 300));
  });
  page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${String(err).slice(0, 300)}`));

  try {
    // ---------- 工作台 ----------
    await page.goto(WEB, { waitUntil: "networkidle2", timeout: 90000 });
    const cards = await page.$$eval('a[href^="/reader/"]', (nodes) => nodes.length);
    const body = await page.evaluate(() => document.body.innerText);
    record("工作台论文卡片", cards >= 1, `找到 ${cards} 个进入阅读器的链接`);
    record("健康徽标", body.includes("mock") || body.includes("live") || body.includes("Embedding"), "顶部状态徽标可见");
    await page.screenshot({ path: join(OUT, "01-workspace.png"), fullPage: false });

    // ---------- 阅读器 ----------
    const readerUrl = `${WEB}/reader/${target.paper_id}`;
    await page.goto(readerUrl, { waitUntil: "networkidle2", timeout: 90000 });
    await page.waitForFunction(
      () => !document.body.innerText.includes("后端未连接"),
      { timeout: 30000 },
    );
    const pdfImg = await page.$$eval('img[src*="/pages/"]', (nodes) =>
      nodes.map((n) => ({ src: n.getAttribute("src"), w: n.naturalWidth })),
    );
    record("PDF 页面渲染", pdfImg.length > 0 && pdfImg[0].w > 200, `页面图片 ${pdfImg.length} 张，宽度 ${pdfImg[0]?.w ?? 0}px`);
    const readerText = await page.evaluate(() => document.body.innerText);
    const outlineHit = ["Abstract", "Introduction", "Method", "Experiments", "References"].filter((k) =>
      readerText.includes(k),
    );
    record("标题树渲染", outlineHit.length >= 2, `命中章节 ${outlineHit.join("/") || "无"}`);
    await page.screenshot({ path: join(OUT, "02-reader.png"), fullPage: false });

    // ---------- Copilot 流式问答 ----------
    const box = await page.$("textarea");
    if (!box) throw new Error("未找到 Copilot 输入框");
    await box.click();
    await box.type("哪篇论文在 Defects4J 上报告了 mutation score？", { delay: 12 });
    const sendClicked = await page.evaluate(() => {
      const buttons = Array.from(document.querySelectorAll("button"));
      const btn = buttons.find((b) => /发送|提问|Send|问/.test(b.textContent || "") && !b.disabled);
      if (btn) {
        btn.click();
        return true;
      }
      return false;
    });
    if (!sendClicked) await box.press("Enter");
    await page.waitForFunction(() => document.body.innerText.includes("[S1]"), { timeout: 90000 });
    const chatText = await page.evaluate(() => document.body.innerText);
    record("流式回答含溯源标注", chatText.includes("[S1]"), "页面出现 [S1] 引用标注");
    const sourceCards = await page.evaluate(() => {
      const text = document.body.innerText;
      return /来源|原文|p\.\d+/i.test(text);
    });
    record("来源卡片可见", sourceCards, "页面出现来源/页码信息");
    await page.screenshot({ path: join(OUT, "03-chat.png"), fullPage: false });

    // ---------- 图谱面板 ----------
    await page.evaluate(() => {
      const tab = Array.from(document.querySelectorAll("button")).find((b) => /图谱/.test(b.textContent || ""));
      tab?.click();
    });
    await new Promise((resolve) => setTimeout(resolve, 3500));
    const hasCanvas = await page.$$eval("canvas", (nodes) => nodes.length);
    record("引用图谱渲染", hasCanvas > 0, `canvas 数量 ${hasCanvas}`);
    await page.screenshot({ path: join(OUT, "04-graph.png"), fullPage: false });
  } finally {
    await browser.close();
  }

  record("控制台无严重报错", consoleErrors.length === 0, consoleErrors.slice(0, 3).join(" | ") || "无 error");
  const failed = results.filter((r) => !r.ok);
  console.log(`\n截图目录: ${OUT}`);
  console.log(`结果: ${results.length - failed.length}/${results.length} 通过`);
  if (failed.length) {
    console.log(`失败项: ${failed.map((f) => f.name).join(", ")}`);
    process.exit(1);
  }
}

main().catch((err) => {
  console.error("验收脚本异常:", err);
  process.exit(2);
});
