/**
 * Đo hộp bao DOM (getBoundingClientRect) & cỡ chữ thực (computed fontSize) cho toàn bộ phần tử chữ HyperFrames V6.1.
 * Xuất đầy đủ elements[] để lưu thành qa/layout_report.json và assert tự động trong qa_video.py:
 * - Mọi chữ hiển thị phải có font_size_px >= minFontPx (mặc định 36px).
 * - Mọi bbox chữ phải nằm gọn trong 1080x1920 với lề an toàn chung >= marginPx (V6.1 mặc định 64px).
 * - #chapter-badge top >= chapterMinY (V6.1 mặc định 192px, ~10% chiều cao dưới thanh tab TikTok).
 * - Mọi nhãn nửa trên y >= 260px và cách #logo-pill >= 24px.
 *
 * Dùng: node check_dom_bounds.mjs <projDir> <samplesJsonPath> [chromePath] [marginPx] [minFontPx] [chapterMinY]
 */
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import puppeteer from "puppeteer-core";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".svg": "image/svg+xml",
  ".json": "application/json; charset=utf-8",
};

function startStaticServer(rootDir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const cleanUrl = (req.url || "/").split("?")[0];
      if (cleanUrl === "/favicon.ico") {
        res.writeHead(204);
        res.end();
        return;
      }
      const rel = cleanUrl === "/" ? "index.html" : cleanUrl.replace(/^\/+/, "");
      const filePath = path.resolve(rootDir, rel);
      if (!filePath.startsWith(path.resolve(rootDir)) || !fs.existsSync(filePath)) {
        res.writeHead(404);
        res.end("Not found");
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, port: addr.port });
    });
  });
}

async function main() {
  const [projDir, samplesPath, chromeArg, marginArg, minFontArg, chapterMinYArg] = process.argv.slice(2);
  if (!projDir || !samplesPath) {
    console.error("Usage: node check_dom_bounds.mjs <projDir> <samplesJsonPath> [chromePath] [marginPx] [minFontPx] [chapterMinY]");
    process.exit(2);
  }
  const chromePath =
    chromeArg ||
    process.env.HYPERFRAMES_BROWSER_PATH ||
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
  const MARGIN_PX = Number(marginArg || 64);
  const MIN_FONT_PX = Number(minFontArg || 36);
  const CHAPTER_MIN_Y = Number(chapterMinYArg || 192);

  const samples = JSON.parse(fs.readFileSync(samplesPath, "utf-8"));
  const { server, port } = await startStaticServer(projDir);
  let browser;
  try {
    browser = await puppeteer.launch({
      executablePath: chromePath,
      headless: "new",
      args: [
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--window-size=1080,1920",
      ],
    });
    const page = await browser.newPage();
    const consoleErrors = [];
    page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(`console.error: ${msg.text()}`);
    });
    await page.setViewport({ width: 1080, height: 1920, deviceScaleFactor: 1 });
    await page.goto(`http://127.0.0.1:${port}/index.html`, { waitUntil: "networkidle0" });

    const violations = [];
    const allElements = [];
    let checkedElements = 0;
    let minObservedFont = null;
    let minObservedMargin = null;

    for (const sample of samples) {
      const res = await page.evaluate(
        (smp, cfg) => {
          const tl = window.__timelines && window.__timelines.main;
          if (!tl) return { error: "timeline main not found", items: [], elements: [] };
          tl.seek(Number(smp.t), false);

          const textSelectors = [
            ".hero-badge-lbl",
            ".kt-kicker",
            ".kt-big",
            ".kt-sub",
            ".fz-callout-txt",
            ".cp-label",
            ".ml-label",
            ".rr-label",
            ".fbp-label",
            ".ai-illust-badge",
            ".hud-toast-txt",
            ".dg-title",
            ".dg-node-title",
            ".dg-node-sub",
            ".dg-edge-lbl",
            ".dg-footer",
            ".sc-badge",
            ".cc-title",
            ".cc-val",
            ".cc-lbl",
            "#chapter-badge",
            ".chapter-badge",
            ".ho-brand",
            ".ho-domain",
            ".ho-services",
            /* V6.1 Infinite-Stage selectors */
            ".sm-title",
            ".sm-ctx-pill",
            ".sm-node-lbl",
            ".sm-bubble",
            ".sm-center-lbl",
            ".bk-kicker",
            ".bk-text",
            ".bk-sub",
            ".bk-pin-lbl",
            ".bk-icon-lbl",
            ".su-title",
            ".su-row-title",
            ".su-row-sub",
            ".su-row-val",
          ];
          const boxOnlySelectors = [
            ".kt-hero-icons",
            ".hero-badge",
            ".fz-callout",
            ".hud-toast",
            ".lottie-overlay",
            ".dg-node",
            ".cc-card",
            ".bk-pin-card",
            ".su-frame",
          ];
          const textSelectorSet = new Set(textSelectors);
          const allSelectors = [...textSelectors, ...boxOnlySelectors];

          const MARGIN = cfg.marginPx;
          const MIN_FONT = cfg.minFontPx;
          const CHAPTER_MIN_Y = cfg.chapterMinY;
          const W = 1080;
          const H = 1920;
          const LOGO_CLEARANCE = 24;
          const bad = [];
          const records = [];
          let seen = 0;

          function isElementVisible(el) {
            let cur = el;
            while (cur && cur !== document.body) {
              const st = window.getComputedStyle(cur);
              if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) <= 0.08) {
                return false;
              }
              cur = cur.parentElement;
            }
            return true;
          }

          function getClippingAncestors(el) {
            const clips = [];
            let cur = el.parentElement;
            while (cur && cur !== document.body) {
              const st = window.getComputedStyle(cur);
              if (st.overflow === "hidden" || st.overflowX === "hidden" || st.overflowY === "hidden") {
                if (!cur.classList.contains("su-scroll-viewport")) {
                  clips.push(cur.getBoundingClientRect());
                }
              }
              cur = cur.parentElement;
            }
            return clips;
          }

          const els = document.querySelectorAll(allSelectors.join(","));
          const logoEl = document.getElementById("logo-pill");
          const logoVisible = logoEl ? isElementVisible(logoEl) : false;
          const logoRect = logoVisible ? logoEl.getBoundingClientRect() : null;

          for (const el of els) {
            if (!isElementVisible(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.width < 2 || r.height < 2) continue;

            // Bỏ qua các dòng scrolling_ui_card đang cuộn ngoài viewport của chính danh sách cuộn
            const scrollVp = el.closest(".su-scroll-viewport");
            if (scrollVp) {
              const vpR = scrollVp.getBoundingClientRect();
              if (r.bottom < vpR.top + 4 || r.top > vpR.bottom - 4) continue;
            }

            seen += 1;
            const cs = window.getComputedStyle(el);
            const fontSizePx = parseFloat(cs.fontSize) || 0;
            const txt = (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 56);
            const tagInfo = `${el.id ? "#" + el.id : "." + Array.from(el.classList).join(".")}`;
            const isTextEl = textSelectors.some((sel) => el.matches(sel));
            const issues = [];

            const mLeft = r.left;
            const mRight = W - r.right;
            const mTop = r.top;
            const mBottom = H - r.bottom;
            const minEdgeMargin = Math.min(mLeft, mRight, mTop, mBottom);

            if (r.left < MARGIN - 1) issues.push(`left=${r.left.toFixed(1)} < ${MARGIN}`);
            if (r.right > W - MARGIN + 1) issues.push(`right=${r.right.toFixed(1)} > ${W - MARGIN}`);
            if (r.top < MARGIN - 1) issues.push(`top=${r.top.toFixed(1)} < ${MARGIN}`);
            if (r.bottom > H - MARGIN + 1) issues.push(`bottom=${r.bottom.toFixed(1)} > ${H - MARGIN}`);

            if (isTextEl && txt.length > 0 && fontSizePx < MIN_FONT - 0.5) {
              issues.push(`font_size=${fontSizePx.toFixed(1)}px < ${MIN_FONT}px (R4)`);
            }

            if ((el.id === "chapter-badge" || el.classList.contains("chapter-badge")) && r.top < CHAPTER_MIN_Y - 1) {
              issues.push(`chapter_badge top=${r.top.toFixed(1)} < ${CHAPTER_MIN_Y} (R6)`);
            }
            if (el.classList.contains("lottie-overlay")) {
              if (r.top < 238) issues.push(`lottie_overlay top=${r.top.toFixed(1)} < 240 (R6)`);
              if (r.bottom > 1252) issues.push(`lottie_overlay bottom=${r.bottom.toFixed(1)} > 1248 (R5)`);
            }

            if (logoRect && el.id !== "logo-pill" && !logoEl.contains(el)) {
              const dx = Math.max(0, logoRect.left - r.right, r.left - logoRect.right);
              const dy = Math.max(0, logoRect.top - r.bottom, r.top - logoRect.bottom);
              const gap = Math.hypot(dx, dy);
              if (gap < LOGO_CLEARANCE - 0.5) {
                issues.push(`logo_clearance=${gap.toFixed(1)}px < ${LOGO_CLEARANCE}px`);
              }
            }

            const isTopLabel =
              el.classList.contains("fz-callout") ||
              el.classList.contains("cp-label") ||
              el.classList.contains("ml-label") ||
              el.classList.contains("rr-label") ||
              el.classList.contains("fbp-label") ||
              el.classList.contains("bk-pin-lbl") ||
              (el.classList.contains("sc-badge") && el.classList.contains("top")) ||
              (el.classList.contains("hud-toast") && el.classList.contains("top-dock"));
            if (isTopLabel && r.top < 259.5) {
              issues.push(`top_label y=${r.top.toFixed(1)} < 260px (R6)`);
            }

            const clips = getClippingAncestors(el);
            for (const cr of clips) {
              if (r.left < cr.left - 2) issues.push(`clipped_left (${r.left.toFixed(1)} < ${cr.left.toFixed(1)})`);
              if (r.right > cr.right + 2) issues.push(`clipped_right (${r.right.toFixed(1)} > ${cr.right.toFixed(1)})`);
              if (r.top < cr.top - 2) issues.push(`clipped_top (${r.top.toFixed(1)} < ${cr.top.toFixed(1)})`);
              if (r.bottom > cr.bottom + 2) issues.push(`clipped_bottom (${r.bottom.toFixed(1)} > ${cr.bottom.toFixed(1)})`);
            }

            const rec = {
              beat_id: smp.beat_id,
              phase: smp.phase,
              time_s: Number(smp.abs_t ?? smp.t),
              element: tagInfo,
              is_text: isTextEl && txt.length > 0,
              text: txt,
              font_size_px: Number(fontSizePx.toFixed(1)),
              bbox: {
                left: Number(r.left.toFixed(1)),
                top: Number(r.top.toFixed(1)),
                right: Number(r.right.toFixed(1)),
                bottom: Number(r.bottom.toFixed(1)),
                width: Number(r.width.toFixed(1)),
                height: Number(r.height.toFixed(1)),
              },
              min_edge_margin_px: Number(minEdgeMargin.toFixed(1)),
              pass: issues.length === 0,
              issues,
            };
            records.push(rec);

            if (issues.length > 0) {
              bad.push({
                beat_id: smp.beat_id,
                phase: smp.phase,
                time_s: Number(smp.abs_t ?? smp.t),
                element: tagInfo,
                text: txt,
                font_size_px: Number(fontSizePx.toFixed(1)),
                issues,
              });
            }
          }
          return { seen, items: bad, elements: records };
        },
        sample,
        { marginPx: MARGIN_PX, minFontPx: MIN_FONT_PX, chapterMinY: CHAPTER_MIN_Y }
      );

      if (res.error) {
        violations.push({
          beat_id: sample.beat_id,
          phase: sample.phase,
          time_s: sample.abs_t ?? sample.t,
          element: "timeline",
          text: "",
          issues: [res.error],
        });
      } else {
        checkedElements += res.seen;
        violations.push(...res.items);
        for (const elRec of res.elements) {
          allElements.push(elRec);
          if (elRec.is_text && (minObservedFont === null || elRec.font_size_px < minObservedFont)) {
            minObservedFont = elRec.font_size_px;
          }
          if (minObservedMargin === null || elRec.min_edge_margin_px < minObservedMargin) {
            minObservedMargin = elRec.min_edge_margin_px;
          }
        }
      }
    }

    for (const ce of consoleErrors) {
      violations.push({
        beat_id: "global",
        phase: "console",
        time_s: 0,
        element: "console",
        text: "",
        issues: [ce],
      });
    }

    console.log(
      JSON.stringify(
        {
          pass: violations.length === 0,
          margin_px: MARGIN_PX,
          min_font_size_px: MIN_FONT_PX,
          chapter_min_y_px: CHAPTER_MIN_Y,
          checked_samples: samples.length,
          checked_elements: checkedElements,
          min_observed_font_px: minObservedFont,
          min_observed_margin_px: minObservedMargin,
          console_errors: consoleErrors,
          violations,
          elements: allElements,
        },
        null,
        2
      )
    );
  } finally {
    if (browser) await browser.close();
    server.close();
  }
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
