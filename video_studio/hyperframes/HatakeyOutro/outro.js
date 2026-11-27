/* Module dùng chung HatakeyOutro V5 (2.5s) — Pixel-Exact Vector Stroke Reveal + PNG Cross-fade.
 * - Dùng trực tiếp path vector từ file chính thức hatakey_logo.svg (không vẽ tay lại).
 * - 0.00–0.65s: Vẽ nét stroke-dashoffset giữ nguyên màu xanh gốc #0CAD4B.
 * - 0.55–0.85s: Cross-fade mượt sang đúng ảnh hatakey_logo.png gốc (sai lệch pixel = 0).
 * - 0.50–1.36s: Hiện tuần tự ĐIỆN TỬ HATAKEY -> hatakey.com.vn -> PCB · PCBA · Linh kiện chính hãng (>= 36px).
 * - 1.36–2.50s (1.14s <= 1.2s): Hold hợp lệ cuối outro + đường mạch PCB chạy sáng liên tục.
 */
(function () {
  const TRACE_PATHS = [
    { d: "M -20 260 H 240 L 340 360 H 540", color: "#00E5FF" },
    { d: "M 1100 300 H 820 L 720 400 H 540", color: "#22E58B" },
    { d: "M -20 560 H 170 L 260 470 H 390", color: "#0CAD4B" },
    { d: "M 1100 600 H 900 L 810 510 H 690", color: "#00E5FF" },
    { d: "M -20 900 H 200 L 290 810 H 420", color: "#22E58B" },
    { d: "M 1100 940 H 880 L 790 850 H 660", color: "#00E5FF" },
    { d: "M 120 1940 V 1460 L 240 1340 H 470", color: "#0CAD4B" },
    { d: "M 960 1940 V 1440 L 840 1320 H 610", color: "#22E58B" }
  ];

  function escHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function buildStrokeRevealSvg(rawSvgMarkup) {
    if (!rawSvgMarkup || typeof DOMParser === "undefined") return null;
    try {
      const doc = new DOMParser().parseFromString(rawSvgMarkup, "image/svg+xml");
      const svg = doc.querySelector("svg");
      if (!svg) return null;
      // Căn viewBox chính xác theo tight bbox của hatakey_logo.svg để trùng khớp 1:1 với hatakey_logo.png (2000x1078)
      svg.setAttribute("viewBox", "16.4 140.2 461.7 248.8");
      svg.setAttribute("width", "380");
      svg.setAttribute("height", "205");
      svg.setAttribute("preserveAspectRatio", "xMidYMid meet");

      const strokeTargets = [];
      const fillTargets = [];

      // Chuẩn bị stroke-dashoffset trên tất cả <path> nằm ngoài <defs> (vòng chữ C + thân viên thuốc)
      svg.querySelectorAll("g path").forEach((pEl) => {
        const origFill = (pEl.getAttribute("fill") || "").toLowerCase();
        const origStroke = (pEl.getAttribute("stroke") || "").toLowerCase();
        if (origStroke && origStroke !== "none") {
          strokeTargets.push({ el: pEl, isArc: true });
        } else if (origFill && origFill !== "none") {
          // Chuyển thân pill xanh thành viền vẽ nét màu xanh gốc #0cad4b rồi tô fill sau
          pEl.setAttribute("data-orig-fill", origFill);
          pEl.setAttribute("fill", "transparent");
          pEl.setAttribute("stroke", "#0cad4b");
          pEl.setAttribute("stroke-width", "6");
          pEl.setAttribute("stroke-linecap", "round");
          pEl.setAttribute("stroke-linejoin", "round");
          strokeTargets.push({ el: pEl, isArc: false });
        }
      });

      // Các ký tự <use> (HATAKEY, ELECTRONICS, R) xuất hiện đồng bộ sau khi vẽ viền
      svg.querySelectorAll("use").forEach((uEl) => {
        uEl.setAttribute("opacity", "0");
        fillTargets.push(uEl);
      });

      return { svg, strokeTargets, fillTargets };
    } catch (e) {
      return null;
    }
  }

  window.mountHatakeyOutro = function mountHatakeyOutro(containerEl, tl, opts) {
    const startSec = Number(opts && opts.startSec ? opts.startSec : 0);
    const dur = Number(opts && opts.durationSec ? opts.durationSec : 2.5);
    const logoSrc = (opts && opts.logoSrc) || "";
    const logoSvgMarkup = (opts && opts.logoSvgMarkup) || "";
    const brandText = (opts && opts.brandText) || "ĐIỆN TỬ HATAKEY";
    const domainText = (opts && opts.domainText) || "hatakey.com.vn";
    const servicesText = (opts && opts.servicesText) || "PCB · PCBA · Linh kiện chính hãng";

    containerEl.innerHTML = "";
    const svgNS = "http://www.w3.org/2000/svg";
    const bgSvg = document.createElementNS(svgNS, "svg");
    bgSvg.setAttribute("class", "ho-pcb-svg");
    bgSvg.setAttribute("viewBox", "0 0 1080 1920");

    const pulsePaths = [];
    const viaCircles = [];

    const isLightTheme =
      typeof document !== "undefined" &&
      document.body &&
      document.body.getAttribute("data-theme") === "light_editorial";
    const lightTraceMap = {
      "#00E5FF": "#0284C7",
      "#22E58B": "#0CAD4B",
      "#0CAD4B": "#0CAD4B"
    };
    const baseStroke = isLightTheme
      ? "rgba(15, 23, 42, 0.10)"
      : "rgba(0, 229, 255, 0.16)";
    const viaFill = isLightTheme ? "#F4F7FB" : "#071120";

    TRACE_PATHS.forEach((tp) => {
      const traceColor = isLightTheme ? (lightTraceMap[tp.color] || "#0CAD4B") : tp.color;
      const baseLine = document.createElementNS(svgNS, "path");
      baseLine.setAttribute("d", tp.d);
      baseLine.setAttribute("fill", "none");
      baseLine.setAttribute("stroke", baseStroke);
      baseLine.setAttribute("stroke-width", "3");
      baseLine.setAttribute("stroke-linecap", "round");
      baseLine.setAttribute("stroke-linejoin", "round");
      bgSvg.appendChild(baseLine);

      const glowLine = document.createElementNS(svgNS, "path");
      glowLine.setAttribute("d", tp.d);
      glowLine.setAttribute("fill", "none");
      glowLine.setAttribute("stroke", traceColor);
      glowLine.setAttribute("stroke-width", "5");
      glowLine.setAttribute("stroke-linecap", "round");
      glowLine.setAttribute("stroke-linejoin", "round");
      glowLine.setAttribute("stroke-dasharray", "150 480");
      glowLine.setAttribute("stroke-dashoffset", "630");
      glowLine.setAttribute("opacity", isLightTheme ? "0.78" : "0.92");
      bgSvg.appendChild(glowLine);
      pulsePaths.push(glowLine);

      const mEnd = tp.d.match(/(\d+)\s+(\d+)\s*$/);
      if (mEnd) {
        const via = document.createElementNS(svgNS, "circle");
        via.setAttribute("cx", mEnd[1]);
        via.setAttribute("cy", mEnd[2]);
        via.setAttribute("r", "9");
        via.setAttribute("fill", viaFill);
        via.setAttribute("stroke", traceColor);
        via.setAttribute("stroke-width", "4");
        bgSvg.appendChild(via);
        viaCircles.push(via);
      }
    });

    const center = document.createElement("div");
    center.className = "ho-center";
    center.innerHTML =
      `<div class="ho-badge-wrap">` +
        `<div class="ho-halo"></div>` +
        `<div class="ho-logo-card">` +
          `<div class="ho-logo-stage">` +
            `<div class="ho-logo-svg-wrap"></div>` +
            (logoSrc
              ? `<img class="ho-logo-png" src="${escHtml(logoSrc)}" alt="Hatakey Logo" />`
              : `<div class="ho-logo-png" style="font-size:50px;font-weight:900;color:#0CAD4B;display:flex;align-items:center;justify-content:center">${escHtml(brandText)}</div>`) +
          `</div>` +
        `</div>` +
      `</div>` +
      `<div class="ho-brand">${escHtml(brandText)}</div>` +
      `<div class="ho-divider"></div>` +
      `<div class="ho-domain">${escHtml(domainText)}</div>` +
      `<div class="ho-services">${escHtml(servicesText)}</div>`;

    containerEl.appendChild(bgSvg);
    containerEl.appendChild(center);

    const haloEl = center.querySelector(".ho-halo");
    const badgeCard = center.querySelector(".ho-logo-card");
    const svgWrap = center.querySelector(".ho-logo-svg-wrap");
    const pngEl = center.querySelector(".ho-logo-png");
    const brandEl = center.querySelector(".ho-brand");
    const divEl = center.querySelector(".ho-divider");
    const domainEl = center.querySelector(".ho-domain");
    const servEl = center.querySelector(".ho-services");

    // V6.1: Nối crossfade mượt từ beat cuối sang Outro (không để khung tối/chết)
    tl.fromTo(
      containerEl,
      { autoAlpha: 0 },
      { autoAlpha: 1, duration: 0.22, ease: "power2.out" },
      startSec
    );

    // 1. Đường mạch PCB chạy sáng liên tục suốt toàn bộ 2.5s
    pulsePaths.forEach((pl, idx) => {
      tl.fromTo(
        pl,
        { attr: { "stroke-dashoffset": 630 } },
        { attr: { "stroke-dashoffset": -630 }, duration: dur, ease: "none" },
        startSec + (idx % 3) * 0.04
      );
    });
    viaCircles.forEach((vc, idx) => {
      tl.fromTo(
        vc,
        { attr: { r: 7 }, opacity: 0.55 },
        { attr: { r: 12 }, opacity: 1, duration: dur * 0.5, yoyo: true, repeat: 1, ease: "sine.inOut" },
        startSec + (idx % 2) * 0.08
      );
    });

    // 2. Nền huy hiệu & hào quang mở mượt
    tl.fromTo(
      haloEl,
      { opacity: 0.08, scale: 0.48 },
      { opacity: 1, scale: 1.24, duration: 1.32, ease: "power1.out" },
      startSec
    );
    tl.fromTo(
      badgeCard,
      { opacity: 0.35, scale: 0.84, y: 18 },
      { opacity: 1, scale: 1.0, y: 0, duration: 0.38, ease: "back.out(1.6)" },
      startSec
    );

    // 3. Vector stroke-dashoffset reveal từ hatakey_logo.svg -> cross-fade pixel-exact sang hatakey_logo.png
    const vecObj = buildStrokeRevealSvg(logoSvgMarkup);
    if (vecObj) {
      svgWrap.appendChild(vecObj.svg);
      vecObj.strokeTargets.forEach((item, si) => {
        let len = 900;
        try {
          if (typeof item.el.getTotalLength === "function") {
            len = Math.max(60, Math.ceil(item.el.getTotalLength()));
          }
        } catch (e) {}
        item.el.setAttribute("stroke-dasharray", String(len));
        item.el.setAttribute("stroke-dashoffset", String(len));
        tl.to(
          item.el,
          { attr: { "stroke-dashoffset": 0 }, duration: 0.56, ease: "power2.inOut" },
          startSec + 0.04 + si * 0.06
        );
        const origFill = item.el.getAttribute("data-orig-fill");
        if (origFill) {
          tl.to(item.el, { attr: { fill: origFill }, duration: 0.20 }, startSec + 0.48);
        }
      });
      vecObj.fillTargets.forEach((uEl, ui) => {
        tl.to(uEl, { attr: { opacity: 1 }, duration: 0.16 }, startSec + 0.42 + (ui % 6) * 0.025);
      });
      // Cross-fade pixel-exact (sai lệch = 0 ở khung chốt) sang hatakey_logo.png gốc
      tl.fromTo(pngEl, { opacity: 0 }, { opacity: 1, duration: 0.28, ease: "power1.inOut" }, startSec + 0.56);
      tl.to(svgWrap, { opacity: 0, duration: 0.24, ease: "power1.inOut" }, startSec + 0.64);
    } else {
      // Dự phòng nếu chưa truyền svgMarkup: hiện trực tiếp PNG gốc với spring scale
      tl.fromTo(pngEl, { opacity: 0, scale: 0.78 }, { opacity: 1, scale: 1.0, duration: 0.58, ease: "back.out(1.6)" }, startSec);
    }

    // 4. Ba dòng chữ hiện tuần tự (cỡ phụ >= 36px), chốt xong ở 1.36s để giữ hold <= 1.2s cuối
    tl.fromTo(
      brandEl,
      { opacity: 0, y: 32, scale: 0.92 },
      { opacity: 1, y: 0, scale: 1.0, duration: 0.36, ease: "power3.out" },
      startSec + 0.52
    );
    tl.fromTo(
      divEl,
      { opacity: 0, scaleX: 0.05 },
      { opacity: 1, scaleX: 1.0, duration: 0.34, ease: "power2.out" },
      startSec + 0.74
    );
    tl.fromTo(
      domainEl,
      { opacity: 0, y: 28, scale: 0.92 },
      { opacity: 1, y: 0, scale: 1.0, duration: 0.34, ease: "power3.out" },
      startSec + 0.86
    );
    tl.fromTo(
      servEl,
      { opacity: 0, y: 26, scale: 0.90 },
      { opacity: 1, y: 0, scale: 1.0, duration: 0.34, ease: "back.out(1.4)" },
      startSec + 1.02
    );
  };
})();
