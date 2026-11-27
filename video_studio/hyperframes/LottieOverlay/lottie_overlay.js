/**
 * Hatakey Video Studio V5.3 — Component LottieOverlay đồng bộ từng frame.
 * Tuyệt đối KHÔNG dùng autoplay theo đồng hồ thực; điều khiển 100% qua anim.goToAndStop(targetFrame, true)
 * bám theo timeline GSAP của HyperFrames để render headless Chrome mượt, chuẩn từng frame.
 */
(function () {
  window.mountLottieOverlay = function mountLottieOverlay(parentLayer, tl, opts) {
    if (!parentLayer || !tl || !opts || !opts.animationData || typeof window.lottie === "undefined") {
      return null;
    }
    const startSec = Number(opts.startSec || 0);
    const dur = Math.max(0.2, Number(opts.durationSec || 2.0));
    const position = String(opts.position || "top_right").trim().toLowerCase();
    const rawScale = Number(opts.scale ?? 1.0);
    const scale = Math.min(1.6, Math.max(0.3, Number.isFinite(rawScale) ? rawScale : 1.0));
    const loopFlag = opts.loop !== undefined ? Boolean(opts.loop) : true;

    const host = document.createElement("div");
    const posClass = (position === "center" || position === "above_title" || position === "top_right")
      ? position
      : "top_right";
    host.className = `lottie-overlay lottie-pos-${posClass}`;
    host.dataset.lottieName = String(opts.name || "");
    parentLayer.appendChild(host);

    // Áp dụng scale an toàn trên kích thước hộp bao thật để giữ DOM margin >= 40px
    const basePx = Math.round(220 * scale);
    host.style.width = `${basePx}px`;
    host.style.height = `${basePx}px`;
    if (posClass === "center") {
      host.style.marginLeft = `${-Math.round(basePx / 2)}px`;
      host.style.marginTop = `${-Math.round(basePx / 2)}px`;
    } else if (posClass === "above_title") {
      host.style.marginLeft = `${-Math.round(basePx / 2)}px`;
    }

    // Clone animationData để tránh lottie-web biến đổi object dùng chung giữa nhiều beat
    const clonedData = JSON.parse(JSON.stringify(opts.animationData));
    const anim = window.lottie.loadAnimation({
      container: host,
      renderer: "svg",
      loop: false,
      autoplay: false,
      animationData: clonedData,
      rendererSettings: {
        preserveAspectRatio: "xMidYMid meet",
        progressiveLoad: false,
      },
    });

    const ip = Number(clonedData.ip || 0);
    const op = Number(clonedData.op || anim.totalFrames || 60);
    const totalFrames = Math.max(1, op - ip);
    const lottieFps = Math.max(1, Number(clonedData.fr || 30));

    const frameProxy = { elapsed: 0 };
    function syncFrame() {
      const elapsed = Math.max(0, Number(frameProxy.elapsed || 0));
      const rawFrame = elapsed * lottieFps;
      const targetFrame = loopFlag
        ? (rawFrame % totalFrames)
        : Math.min(totalFrames - 0.01, rawFrame);
      anim.goToAndStop(targetFrame, true);
      host.dataset.lottieFrame = targetFrame.toFixed(2);
    }

    // Khởi tạo sẵn frame 0 rồi gắn tween tuyến tính theo timeline chính
    syncFrame();
    tl.fromTo(
      host,
      { opacity: 0.25, scale: 0.86 },
      { opacity: 1, scale: 1.0, duration: Math.min(0.24, dur * 0.20), ease: "back.out(1.4)" },
      startSec
    );
    tl.fromTo(
      frameProxy,
      { elapsed: 0 },
      {
        elapsed: dur,
        duration: dur,
        ease: "none",
        onUpdate: syncFrame,
      },
      startSec
    );

    return { host, anim };
  };
})();
