(() => {
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  if (tg) {
    tg.ready();
    tg.expand();
    try {
      tg.setHeaderColor("#AC121E");
      tg.setBackgroundColor("#F6F4F4");
    } catch (_) {}
  }

  const initData = tg ? (tg.initData || "") : "";
  const state = {
    planYear: 0,
    planMonth: 0,
    selectedDate: "",
    todayIso: "",
    monthPlanData: null,
    monthPlanCache: {}, // "YYYY-M" -> cached monthly payload for 0ms month navigation
    tiktokView: "calendar", // "calendar" | "monthlist" | "topics"
    monthStageFilter: "all",
    scanPlatform: "auto",
    scannedVideos: [],
    scanQueue: [],
    scanBtnState: "idle", // "idle" | "busy" | "done"
    translateQueue: [],
    translateBtnState: "idle", // "idle" | "busy" | "done"
    slotJobs: {}, // slot_id -> {jobId, progress}
    libMode: "channels", // "channels" | "videos"
    channelsTabFilter: "all", // "all" | "scanned" | "reported"
    historySourceFilter: "", // "" | "xay_kenh" | "selected"
    attachTarget: null, // { cacheKey, titleVi }
    openChannelKey: null,
    channelsCache: [],
    channelVideosCache: {}, // channelKey -> full videos payload
    channelLoading: {},
    channelError: {},
    channelSort: {}, // channelKey -> "time" | "views"
    channelFilter: {}, // channelKey -> "all" | "translated"
    channelLimit: {}, // channelKey -> number of visible rows
    channelQuery: {}, // channelKey -> search string inside opened channel
    channelAnalyzeJobs: {}, // channelKey -> { jobId, progress }
    channelHasReport: {}, // channelKey -> boolean (instant UI flag)
    lastScannedChannelKey: null,
    lastScannedMeta: null,
    topicsLoaded: false,
    topicsData: [],
    openTopicCode: null,
    topicFilter: {},
    cloudPersistence: false,
  };

  const ICONS = {
    check: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm-1.2 14.2L6.6 12l1.4-1.4 2.8 2.8 5.4-5.4 1.4 1.4-6.8 6.8z"/></svg>',
    alert: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 14h-2v-2h2v2zm0-4h-2V7h2v5z"/></svg>',
    download: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M12 3a1 1 0 0 1 1 1v9.59l2.3-2.3 1.4 1.42-4.7 4.7-4.7-4.7 1.4-1.42 2.3 2.3V4a1 1 0 0 1 1-1zM4 19h16v2H4v-2z"/></svg>',
    send: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M2.01 21 23 12 2.01 3 2 10l15 2-15 2 .01 7z"/></svg>',
    refresh: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.73 10h-2.08A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z"/></svg>',
    play: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7L8 5z"/></svg>',
    eye: '<svg class="ic-sm" viewBox="0 0 24 24" fill="currentColor"><path d="M12 5C6.5 5 2 9.5 1 12c1 2.5 5.5 7 11 7s10-4.5 11-7c-1-2.5-5.5-7-11-7zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm0-6a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"/></svg>',
    chat: '<svg class="ic-sm" viewBox="0 0 24 24" fill="currentColor"><path d="M4 3h16a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2z"/></svg>',
    clock: '<svg class="ic-sm" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm1 10.4 3.2 1.9-1 1.7-4.2-2.5V7h2v5.4z"/></svg>',
    copy: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M16 2H8a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2zM4 6H3a1 1 0 0 0-1 1v13a2 2 0 0 0 2 2h10a1 1 0 0 0 1-1v-1H5a1 1 0 0 1-1-1V6z"/></svg>',
    link: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M14 3h7v7h-2V6.41l-9.29 9.3-1.42-1.42 9.3-9.29H14V3zM5 5h6v2H7v10h10v-4h2v6H5V5z"/></svg>',
    shield: '<svg class="ic-sm" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2 4 5v6c0 5.55 3.84 10.74 8 12 4.16-1.26 8-6.45 8-12V5l-8-3z"/></svg>',
    chev: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M7.4 8.6 12 13.2l4.6-4.6L18 10l-6 6-6-6 1.4-1.4z"/></svg>',
    spark: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8L12 2z"/></svg>',
    bolt: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M13 2 4 14h6l-1 8 9-12h-6l1-8z"/></svg>',
    search: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M10.5 3a7.5 7.5 0 1 0 4.65 13.38l4.23 4.24 1.42-1.42-4.24-4.23A7.5 7.5 0 0 0 10.5 3zm0 2a5.5 5.5 0 1 1 0 11 5.5 5.5 0 0 1 0-11z"/></svg>',
    doc: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M6 2a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6H6zm7 1.5L18.5 9H13V3.5zM8 12h8v1.8H8V12zm0 3.5h8v1.8H8v-1.8z"/></svg>',
    plus: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M11 4h2v7h7v2h-7v7h-2v-7H4v-2h7V4z"/></svg>',
    trash: '<svg class="ic" viewBox="0 0 24 24" fill="currentColor"><path d="M6 7h12l-1 14H7L6 7zm3-3h6l1 2H8l1-2z"/></svg>',
  };

  function haptic(type = "light") {
    try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(type); } catch (_) {}
  }

  function toast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.add("hidden"), 2400);
  }

  function esc(str) {
    return String(str || "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  async function copyText(text, customMsg = null) {
    const msg = customMsg || `Đã copy: ${text}`;
    try {
      await navigator.clipboard.writeText(text);
      haptic("light");
      toast(msg);
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); haptic("light"); toast(msg); } catch (__) { toast(text); }
      document.body.removeChild(ta);
    }
  }

  async function api(path, opts = {}, retry = true) {
    const headers = Object.assign(
      { "Content-Type": "application/json", "X-Telegram-Init-Data": initData },
      opts.headers || {}
    );
    try {
      const res = await fetch(path, Object.assign({}, opts, { headers }));
      if ((res.status === 502 || res.status === 503 || res.status === 504) && retry) {
        toast("Đang kết nối lại server...");
        await new Promise((r) => setTimeout(r, 2200));
        return api(path, opts, false);
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Lỗi HTTP ${res.status}`);
      return data;
    } catch (err) {
      if (retry && String(err.message || "").toLowerCase().includes("fetch")) {
        toast("Đang kết nối lại server...");
        await new Promise((r) => setTimeout(r, 2200));
        return api(path, opts, false);
      }
      throw err;
    }
  }

  // --- Navigation ---
  function switchTab(name) {
    haptic("light");
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    if (name === "tiktok") loadTikTokPlan(false);
    if (name === "library") { loadStatus(); loadLibraryView(); }
  }
  document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  // --- Tab 3: Translate Video (1-tap Telegram native clipboard paste + post-translate Send Telegram) ---
  function applyPastedLink(txt) {
    const clean = String(txt || "").trim();
    if (!clean) { toast("Bộ nhớ tạm đang trống."); return; }
    const el = document.getElementById("video-url");
    el.value = clean;
    if (state.translateBtnState === "done") {
      state.translateBtnState = "idle";
      updateTranslateButton();
    }
    haptic("light");
    toast("Đã dán link!");
  }

  document.getElementById("btn-paste").addEventListener("click", async () => {
    // 1. Official Telegram Mini App native clipboard API (instant 1-tap paste on mobile!)
    if (tg && typeof tg.readTextFromClipboard === "function") {
      try {
        tg.readTextFromClipboard((txt) => {
          if (txt && String(txt).trim()) {
            applyPastedLink(txt);
          } else if (navigator.clipboard && navigator.clipboard.readText) {
            navigator.clipboard.readText().then(applyPastedLink).catch(() => toast("Bộ nhớ tạm đang trống."));
          } else {
            toast("Bộ nhớ tạm đang trống.");
          }
        });
        return;
      } catch (_) {}
    }
    // 2. Standard browser clipboard fallback
    try {
      const txt = await navigator.clipboard.readText();
      applyPastedLink(txt);
    } catch (_) {
      const el = document.getElementById("video-url");
      el.focus();
      toast("Hãy bấm dán vào ô đang chọn.");
    }
  });

  async function sendFileToTelegram(folder, filename, btnEl = null) {
    if (!folder || !filename) { toast("Không tìm thấy file để gửi."); return; }
    if (btnEl) btnEl.disabled = true;
    try {
      await api("/api/files/send", { method: "POST", body: JSON.stringify({ folder, filename }) });
      haptic("medium");
      toast("Đã gửi file .docx vào Telegram!");
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  function updateTranslateButton() {
    const btn = document.getElementById("btn-translate");
    if (!btn) return;
    const activeCount = state.translateQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    ).length;

    if (activeCount > 0) {
      state.translateBtnState = "busy";
      btn.classList.remove("btn-done-state");
      btn.innerHTML = `<span class="spinner spinner-white"></span><span>Dịch</span>`;
    } else if (state.translateBtnState === "busy" || state.translateBtnState === "done") {
      state.translateBtnState = "done";
      btn.classList.add("btn-done-state");
      btn.innerHTML = `${ICONS.check}<span>Dịch</span>`;
    } else {
      btn.classList.remove("btn-done-state");
      btn.innerHTML = `${ICONS.bolt}<span>Dịch</span>`;
    }
  }

  document.getElementById("video-url").addEventListener("input", () => {
    if (state.translateBtnState === "done") {
      state.translateBtnState = "idle";
      updateTranslateButton();
    }
  });

  function renderTranslateQueue() {
    const wrap = document.getElementById("translate-queue-wrap");
    const list = document.getElementById("translate-queue-list");
    const titleEl = document.getElementById("translate-queue-title");
    if (!state.translateQueue.length) {
      wrap.classList.add("hidden");
      updateTranslateButton();
      return;
    }

    wrap.classList.remove("hidden");
    const activeCount = state.translateQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    ).length;
    titleEl.textContent = activeCount > 0
      ? `Danh sách chờ dịch (${activeCount} đang xử lý / ${state.translateQueue.length})`
      : `Danh sách dịch (${state.translateQueue.length})`;

    list.innerHTML = state.translateQueue.map((item) => {
      const shortUrl = item.url.length > 72 ? item.url.slice(0, 72) + "…" : item.url;
      if (item.status === "submitting" || item.status === "queued") {
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-muted">ĐANG CHỜ</span>
            </div>
            <div class="item-meta" style="margin:2px 0 0;word-break:break-all;">${esc(shortUrl)}</div>
          </div>`;
      }
      if (item.status === "running") {
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-red-soft">ĐANG DỊCH</span>
            </div>
            <div class="item-meta" style="margin:2px 0 0;word-break:break-all;">${esc(shortUrl)}</div>
            <div class="card-sub" style="margin-top:4px;">${esc(item.progress || "Đang xử lý...")}</div>
          </div>`;
      }
      if (item.status === "duplicate") {
        const d = item.dup || {};
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-warn">${ICONS.alert} ĐÃ TRÙNG</span>
              <span class="badge badge-red-soft">${esc((d.platform || "").toUpperCase())}</span>
            </div>
            <div class="item-title" style="margin:4px 0;">${esc(d.title_vi || shortUrl)}</div>
            <div class="item-meta"><code>${esc(d.video_id || "")}</code><span>${esc(d.processed_at || "")}</span></div>
            <div class="item-actions">
              <button class="btn btn-primary btn-sm" type="button" data-q-read="${esc(d.cache_key)}">${ICONS.doc} Đọc bài</button>
              <button class="btn btn-outline btn-sm" type="button" data-q-resend="${esc(d.cache_key)}">${ICONS.send} Gửi Telegram</button>
              <button class="btn btn-soft-red btn-sm" type="button" data-q-force="${esc(item.localId)}">${ICONS.refresh} Dịch lại</button>
            </div>
          </div>`;
      }
      if (item.status === "done") {
        const r = item.result || {};
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-ok">${ICONS.check} HOÀN TẤT</span>
              <span class="badge badge-red">${esc((r.platform || "").toUpperCase())}</span>
            </div>
            <div class="item-title" style="margin:4px 0;">${esc(r.title_vi || shortUrl)}</div>
            <div class="item-actions">
              ${r.cache_key ? `<button class="btn btn-primary btn-sm" type="button" data-q-read="${esc(r.cache_key)}">${ICONS.doc} Đọc bài</button>` : ""}
              ${r.folder && r.filename ? `<button class="btn btn-outline btn-sm" type="button" data-q-send-folder="${esc(r.folder)}" data-q-send-file="${esc(r.filename)}">${ICONS.send} Gửi Telegram</button>` : ""}
              ${r.download_url ? `<a class="btn btn-soft-red btn-sm" href="${r.download_url}" target="_blank">${ICONS.download} .docx</a>` : ""}
            </div>
          </div>`;
      }
      return `
        <div class="item-card">
          <div class="item-top">
            <span class="badge badge-err">${ICONS.alert} LỖI</span>
          </div>
          <div class="item-meta" style="margin:2px 0 4px;word-break:break-all;">${esc(shortUrl)}</div>
          <div class="card-sub" style="color:var(--red);margin-bottom:8px;">${esc(item.error || "Có lỗi xảy ra")}</div>
          <div class="item-actions">
            <button class="btn btn-soft-red btn-sm" type="button" data-q-retry="${esc(item.localId)}">${ICONS.refresh} Thử lại</button>
          </div>
        </div>`;
    }).join("");

    list.querySelectorAll("[data-q-read]").forEach((b) => {
      b.addEventListener("click", () => openSavedArticleReader(b.dataset.qRead));
    });
    list.querySelectorAll("[data-q-send-folder]").forEach((b) => {
      b.addEventListener("click", () => sendFileToTelegram(b.dataset.qSendFolder, b.dataset.qSendFile, b));
    });
    list.querySelectorAll("[data-q-resend]").forEach((b) => {
      b.addEventListener("click", () => resendToTelegram(b.dataset.qResend, b));
    });
    list.querySelectorAll("[data-q-force]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = state.translateQueue.find((x) => x.localId === b.dataset.qForce);
        if (it) {
          state.translateQueue = state.translateQueue.filter((x) => x.localId !== it.localId);
          startTranslate(it.url, true);
        }
      });
    });
    list.querySelectorAll("[data-q-retry]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = state.translateQueue.find((x) => x.localId === b.dataset.qRetry);
        if (it) {
          state.translateQueue = state.translateQueue.filter((x) => x.localId !== it.localId);
          startTranslate(it.url, it.force);
        }
      });
    });

    updateTranslateButton();
  }

  document.getElementById("btn-clear-queue").addEventListener("click", () => {
    state.translateQueue = state.translateQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    );
    if (!state.translateQueue.length) state.translateBtnState = "idle";
    renderTranslateQueue();
  });

  async function startTranslate(urlOverride = null, forceOverride = null) {
    const urlInput = document.getElementById("video-url");
    const url = (urlOverride !== null ? urlOverride : urlInput.value).trim();
    if (!url) { toast("Vui lòng dán link video."); return; }

    // Clear input immediately on click so user can paste the next link right away!
    urlInput.value = "";

    const force = forceOverride !== null ? forceOverride : document.getElementById("opt-force").checked;
    const sendTg = document.getElementById("opt-send-tg").checked;
    const naturalEl = document.getElementById("opt-natural-vn");
    const naturalVn = naturalEl ? naturalEl.checked : true;

    haptic("medium");
    const item = {
      localId: `q_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      url,
      force,
      naturalVn,
      jobId: null,
      status: "submitting",
      progress: "Đang xếp hàng...",
      result: null,
      dup: null,
      error: null,
    };
    state.translateQueue.unshift(item);
    state.translateBtnState = "busy";
    renderTranslateQueue();

    try {
      const resp = await api("/api/translate", {
        method: "POST",
        body: JSON.stringify({ url, force, natural_vn: naturalVn, send_to_telegram: sendTg }),
      });

      if (resp.status === "duplicate") {
        item.status = "duplicate";
        item.dup = resp;
        renderTranslateQueue();
        return;
      }

      item.jobId = resp.job_id;
      item.status = resp.status === "queued" ? "queued" : "running";
      renderTranslateQueue();

      pollJob(resp.job_id, (job) => {
        item.status = job.status;
        item.progress = job.progress || "";
        if (job.status === "done") {
          item.result = job.result || {};
          state.channelVideosCache = {};
          loadStatus();
          haptic("medium");
        } else if (job.status === "error") {
          item.error = job.error || "Lỗi xử lý";
        }
        renderTranslateQueue();
      });
    } catch (err) {
      item.status = "error";
      item.error = err.message;
      renderTranslateQueue();
    }
  }
  document.getElementById("btn-translate").addEventListener("click", () => startTranslate());

  function pollJob(jobId, onUpdate) {
    const tick = async () => {
      try {
        const job = await api(`/api/jobs/${jobId}`);
        onUpdate(job);
        if (job.status === "running" || job.status === "queued") setTimeout(tick, 1800);
      } catch (err) {
        onUpdate({ status: "error", error: err.message });
      }
    };
    tick();
  }

  // --- Tab 2: Multi-Platform Channel Scanner (Bilibili · YouTube · TikTok · Facebook) ---
  const SCAN_PLACEHOLDERS = {
    auto: "Dán link kênh Bilibili, Douyin, YouTube, TikTok, Facebook...",
    bilibili: "Link space.bilibili.com/... hoặc UID số...",
    douyin: "Link douyin.com/user/... hoặc link chia sẻ v.douyin.com/...",
    youtube: "Link youtube.com/@kênh hoặc @handle...",
    tiktok: "Link tiktok.com/@kênh hoặc @username...",
    facebook: "Link facebook.com/tenpage/videos...",
  };

  document.querySelectorAll("#scan-plat-pills .plat-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      state.scanPlatform = btn.dataset.splat || "auto";
      document.querySelectorAll("#scan-plat-pills .plat-pill").forEach((x) => x.classList.toggle("active", x === btn));
      const inp = document.getElementById("channel-input");
      if (inp) inp.placeholder = SCAN_PLACEHOLDERS[state.scanPlatform] || SCAN_PLACEHOLDERS.auto;
    });
  });

  function syncScanPresetPills(val) {
    const v = String(val);
    document.querySelectorAll("#scan-limit-presets [data-scan-preset]").forEach((b) => {
      b.classList.toggle("active", b.dataset.scanPreset === v);
    });
  }

  document.querySelectorAll("#scan-limit-presets [data-scan-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      const val = btn.dataset.scanPreset;
      document.getElementById("scan-limit").value = val;
      syncScanPresetPills(val);
    });
  });

  document.getElementById("scan-limit").addEventListener("input", (e) => {
    syncScanPresetPills(String(e.target.value || "").trim());
  });

  function confirmDialog(msg) {
    return new Promise((resolve) => {
      if (tg && typeof tg.showConfirm === "function") {
        try {
          tg.showConfirm(msg, (ok) => resolve(Boolean(ok)));
          return;
        } catch (_) {}
      }
      resolve(window.confirm(msg));
    });
  }

  function applyPastedChannelLink(txt) {
    const clean = String(txt || "").trim();
    if (!clean) { toast("Bộ nhớ tạm đang trống."); return; }
    const el = document.getElementById("channel-input");
    el.value = clean;
    if (state.scanBtnState === "done") {
      state.scanBtnState = "idle";
      updateScanButton();
    }
    haptic("light");
    toast("Đã dán link kênh!");
  }

  document.getElementById("btn-scan-paste").addEventListener("click", async () => {
    if (tg && typeof tg.readTextFromClipboard === "function") {
      try {
        tg.readTextFromClipboard((txt) => {
          if (txt && String(txt).trim()) {
            applyPastedChannelLink(txt);
          } else if (navigator.clipboard && navigator.clipboard.readText) {
            navigator.clipboard.readText().then(applyPastedChannelLink).catch(() => toast("Bộ nhớ tạm đang trống."));
          } else {
            toast("Bộ nhớ tạm đang trống.");
          }
        });
        return;
      } catch (_) {}
    }
    try {
      const txt = await navigator.clipboard.readText();
      applyPastedChannelLink(txt);
    } catch (_) {
      const el = document.getElementById("channel-input");
      el.focus();
      toast("Hãy bấm dán vào ô đang chọn.");
    }
  });

  document.getElementById("channel-input").addEventListener("input", () => {
    if (state.scanBtnState === "done") {
      state.scanBtnState = "idle";
      updateScanButton();
    }
  });

  function updateScanButton() {
    const btn = document.getElementById("btn-scan");
    if (!btn) return;
    const activeCount = state.scanQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    ).length;

    if (activeCount > 0) {
      state.scanBtnState = "busy";
      btn.classList.remove("btn-done-state");
      btn.innerHTML = `<span class="spinner spinner-white"></span><span>Quét</span>`;
    } else if (state.scanBtnState === "busy" || state.scanBtnState === "done") {
      state.scanBtnState = "done";
      btn.classList.add("btn-done-state");
      btn.innerHTML = `${ICONS.check}<span>Quét</span>`;
    } else {
      btn.classList.remove("btn-done-state");
      btn.innerHTML = `${ICONS.search}<span>Quét</span>`;
    }
  }

  function updateScanResultAnalyzeBtn() {
    const btn = document.getElementById("btn-scan-analyze");
    if (!btn) return;
    const ck = state.lastScannedChannelKey;
    if (!ck) { btn.classList.add("hidden"); return; }
    btn.classList.remove("hidden");
    const running = state.channelAnalyzeJobs[ck];
    const hasRep = Boolean(state.channelHasReport[ck]);
    if (running) {
      btn.disabled = true;
      btn.className = "btn btn-soft-red btn-sm";
      btn.innerHTML = `<span class="spinner"></span><span>Đang phân tích</span>`;
    } else if (hasRep) {
      btn.disabled = false;
      btn.className = "btn btn-primary btn-sm";
      btn.innerHTML = `${ICONS.doc}<span>Báo cáo</span>`;
    } else {
      btn.disabled = false;
      btn.className = "btn btn-soft-red btn-sm";
      btn.innerHTML = `${ICONS.spark}<span>Phân tích</span>`;
    }
  }

  function showScanResultBox(r) {
    if (!r) return;
    const resBox = document.getElementById("scan-results-box");
    resBox.classList.remove("hidden");
    document.getElementById("scan-platform-badge").textContent = (r.platform_label || r.platform || "KÊNH").toUpperCase();
    document.getElementById("scan-channel-title").textContent = r.channel_name_vi || r.channel_name || "";
    const capNote = r.translated_cap ? ` · Đã dịch Top ${r.translated_cap}` : "";
    document.getElementById("scan-channel-meta").textContent = `${r.total_videos} video${capNote}${r.mid ? ` · ${r.mid}` : ""}`;
    document.getElementById("scan-xlsx-link").href = r.download_url;
    state.lastScannedChannelKey = r.channel_key || null;
    state.lastScannedMeta = r;
    document.getElementById("btn-scan-open-kho").classList.toggle("hidden", !state.lastScannedChannelKey);
    updateScanResultAnalyzeBtn();
    state.scannedVideos = r.videos || [];
    document.getElementById("scan-filter").value = "";
    renderScanList("");
  }

  document.getElementById("btn-scan-analyze").addEventListener("click", () => {
    const ck = state.lastScannedChannelKey;
    if (!ck) return;
    if (state.channelHasReport[ck]) {
      openChannelReportReader(ck);
    } else {
      const m = state.lastScannedMeta || {};
      startChannelAnalyze(ck, { platform: m.platform || "", totalScanned: m.total_videos || 1, forceRescan: false });
    }
  });

  function openChannelInKho(channelKey) {
    if (!channelKey) return;
    state.libMode = "channels";
    state.openChannelKey = channelKey;
    document.querySelectorAll("#lib-subtabs .subtab").forEach((x) => x.classList.toggle("active", x.dataset.libtab === "channels"));
    document.getElementById("channels-list").classList.remove("hidden");
    document.getElementById("channels-filter-bar").classList.remove("hidden");
    document.getElementById("history-source-bar").classList.add("hidden");
    document.getElementById("history-list").classList.add("hidden");
    switchTab("library");
  }

  document.getElementById("btn-scan-open-kho").addEventListener("click", () => {
    openChannelInKho(state.lastScannedChannelKey);
  });

  function renderScanQueue() {
    const wrap = document.getElementById("scan-queue-wrap");
    const list = document.getElementById("scan-queue-list");
    const titleEl = document.getElementById("scan-queue-title");
    if (!state.scanQueue.length) {
      wrap.classList.add("hidden");
      updateScanButton();
      return;
    }

    wrap.classList.remove("hidden");
    const activeCount = state.scanQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    ).length;
    titleEl.textContent = activeCount > 0
      ? `Danh sách chờ quét (${activeCount} đang chờ/quét · ${state.scanQueue.length})`
      : `Danh sách đã quét (${state.scanQueue.length})`;

    list.innerHTML = state.scanQueue.map((item) => {
      const shortCh = item.channel.length > 68 ? item.channel.slice(0, 68) + "…" : item.channel;
      if (item.status === "submitting" || item.status === "queued") {
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-muted">ĐANG CHỜ LƯỢT</span>
              <span class="card-sub">${item.maxVideos > 0 ? `${item.maxVideos} video` : "Toàn bộ"}</span>
            </div>
            <div class="item-meta" style="margin:2px 0 0;word-break:break-all;">${esc(shortCh)}</div>
          </div>`;
      }
      if (item.status === "running") {
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-red-soft">ĐANG QUÉT</span>
              <span class="card-sub">${item.maxVideos > 0 ? `${item.maxVideos} video` : "Toàn bộ"}</span>
            </div>
            <div class="item-meta" style="margin:2px 0 0;word-break:break-all;">${esc(shortCh)}</div>
            <div class="card-sub" style="margin-top:4px;">${esc(item.progress || "Đang lấy danh sách video...")}</div>
          </div>`;
      }
      if (item.status === "done") {
        const r = item.result || {};
        const ck = r.channel_key || "";
        const anJob = ck ? state.channelAnalyzeJobs[ck] : null;
        const hasRep = ck ? Boolean(state.channelHasReport[ck]) : false;
        let analyzeBtnHtml = "";
        if (ck) {
          if (anJob) {
            analyzeBtnHtml = `<button class="btn btn-soft-red btn-sm" type="button" disabled><span class="spinner"></span> Phân tích</button>`;
          } else if (hasRep) {
            analyzeBtnHtml = `<button class="btn btn-primary btn-sm" type="button" data-sq-report="${esc(ck)}">${ICONS.doc} Báo cáo</button>`;
          } else {
            analyzeBtnHtml = `<button class="btn btn-soft-red btn-sm" type="button" data-sq-analyze="${esc(ck)}" data-sq-plat="${esc(r.platform || "")}" data-sq-cnt="${Number(r.total_videos || 0)}">${ICONS.spark} Phân tích</button>`;
          }
        }
        return `
          <div class="item-card">
            <div class="item-top">
              <span class="badge badge-ok">${ICONS.check} HOÀN TẤT</span>
              <span class="badge badge-red">${esc((r.platform_label || r.platform || "KÊNH").toUpperCase())}</span>
            </div>
            <div class="item-title" style="margin:4px 0 2px;">${esc(r.channel_name_vi || r.channel_name || shortCh)}</div>
            <div class="item-meta">${Number(r.total_videos || 0).toLocaleString()} video${r.translated_cap ? ` · Dịch Top ${r.translated_cap}` : ""}</div>
            ${anJob ? `<div class="card-sub" style="color:var(--red);margin-bottom:6px;">${esc(anJob.progress || "Đang phân tích bằng Gemini...")}</div>` : ""}
            <div class="item-actions">
              ${analyzeBtnHtml}
              <button class="btn btn-outline btn-sm" type="button" data-sq-view="${esc(item.localId)}">${ICONS.doc} Xem</button>
              ${ck ? `<button class="btn btn-outline btn-sm" type="button" data-sq-kho="${esc(ck)}">${ICONS.link} Kho</button>` : ""}
              ${r.download_url ? `<a class="btn btn-outline btn-sm" href="${r.download_url}" target="_blank">${ICONS.download} Excel</a>` : ""}
            </div>
          </div>`;
      }
      return `
        <div class="item-card">
          <div class="item-top">
            <span class="badge badge-err">${ICONS.alert} LỖI</span>
          </div>
          <div class="item-meta" style="margin:2px 0 4px;word-break:break-all;">${esc(shortCh)}</div>
          <div class="card-sub" style="color:var(--red);margin-bottom:8px;">${esc(item.error || "Quét kênh thất bại")}</div>
          <div class="item-actions">
            <button class="btn btn-soft-red btn-sm" type="button" data-sq-retry="${esc(item.localId)}">${ICONS.refresh} Thử lại</button>
          </div>
        </div>`;
    }).join("");

    list.querySelectorAll("[data-sq-view]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = state.scanQueue.find((x) => x.localId === b.dataset.sqView);
        if (it && it.result) {
          showScanResultBox(it.result);
          document.getElementById("scan-results-box").scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
    });
    list.querySelectorAll("[data-sq-kho]").forEach((b) => {
      b.addEventListener("click", () => openChannelInKho(b.dataset.sqKho));
    });
    list.querySelectorAll("[data-sq-analyze]").forEach((b) => {
      b.addEventListener("click", () => startChannelAnalyze(b.dataset.sqAnalyze, {
        platform: b.dataset.sqPlat || "",
        totalScanned: Number(b.dataset.sqCnt || 0),
        forceRescan: false,
      }));
    });
    list.querySelectorAll("[data-sq-report]").forEach((b) => {
      b.addEventListener("click", () => openChannelReportReader(b.dataset.sqReport));
    });
    list.querySelectorAll("[data-sq-retry]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = state.scanQueue.find((x) => x.localId === b.dataset.sqRetry);
        if (it) {
          state.scanQueue = state.scanQueue.filter((x) => x.localId !== it.localId);
          startChannelScan(it.channel, it.platform, it.maxVideos, it.doTranslate);
        }
      });
    });

    updateScanButton();
  }

  document.getElementById("btn-clear-scan-queue").addEventListener("click", () => {
    state.scanQueue = state.scanQueue.filter((x) =>
      x.status === "submitting" || x.status === "queued" || x.status === "running"
    );
    if (!state.scanQueue.length) state.scanBtnState = "idle";
    renderScanQueue();
  });

  async function startChannelScan(chOverride = null, platOverride = null, maxOverride = null, translateOverride = null) {
    const chInput = document.getElementById("channel-input");
    const ch = (chOverride !== null ? chOverride : chInput.value).trim();
    const maxV = maxOverride !== null
      ? maxOverride
      : Math.max(0, Math.min(5000, parseInt(document.getElementById("scan-limit").value || "0", 10) || 0));
    const plat = platOverride !== null ? platOverride : state.scanPlatform;
    const doTranslate = translateOverride !== null
      ? translateOverride
      : document.getElementById("opt-scan-translate").checked;

    if (!ch) { toast("Nhập link kênh hoặc @handle / UID."); return; }

    // Confirm estimated Apify credit cost when scanning >200 Douyin videos (before clearing input)
    const isDouyin = plat === "douyin" || /douyin\.com|iesdouyin\.com|^MS4wLjAB/i.test(ch);
    if (isDouyin && (maxV === 0 || maxV > 200)) {
      const est = maxV === 0 ? 1000 : maxV;
      const estCost = (est * 0.003).toFixed(2);
      const ok = await confirmDialog(
        `Quét ${maxV === 0 ? "toàn bộ (~1000)" : est} video Douyin qua Apify ước tính tốn khoảng ~$${estCost} credit (gói miễn phí có $5/tháng).\n\nBạn có muốn tiếp tục quét không?`
      );
      if (!ok) return;
    }

    // Clear input immediately so user can continuously paste and enqueue the next channel!
    chInput.value = "";
    haptic("medium");

    const item = {
      localId: `sq_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      channel: ch,
      platform: plat,
      maxVideos: maxV,
      doTranslate,
      jobId: null,
      status: "submitting",
      progress: "Đang xếp hàng...",
      result: null,
      error: null,
    };
    state.scanQueue.unshift(item);
    state.scanBtnState = "busy";
    renderScanQueue();

    try {
      const resp = await api("/api/scan", {
        method: "POST",
        body: JSON.stringify({ channel: ch, platform: plat, max_videos: maxV, translate: doTranslate, send_to_telegram: true }),
      });
      item.jobId = resp.job_id;
      item.status = resp.status === "queued" ? "queued" : "running";
      renderScanQueue();

      pollJob(resp.job_id, (job) => {
        item.status = job.status;
        item.progress = job.progress || "";
        if (job.status === "done") {
          item.result = job.result || {};
          state.channelVideosCache = {};
          showScanResultBox(item.result);
          haptic("medium");
        } else if (job.status === "error") {
          item.error = job.error || "Quét kênh thất bại";
        }
        renderScanQueue();
      });
    } catch (err) {
      item.status = "error";
      item.error = err.message;
      renderScanQueue();
    }
  }

  document.getElementById("btn-scan").addEventListener("click", () => startChannelScan());

  document.getElementById("scan-filter").addEventListener("input", (e) => renderScanList(e.target.value));

  function renderScanList(query) {
    const q = (query || "").trim().toLowerCase();
    const list = document.getElementById("scan-video-list");
    const filtered = state.scannedVideos.filter((v) => !q || (v.title_vi || "").toLowerCase().includes(q) || (v.bvid || "").toLowerCase().includes(q));
    list.innerHTML = filtered.slice(0, 80).map((v) => `
      <div class="item-card">
        <div class="item-title">${esc(v.title_vi)}</div>
        <div class="item-meta">
          <span class="meta-chip">${ICONS.eye} ${Number(v.views || 0).toLocaleString()}</span>
          <span class="meta-chip">${ICONS.chat} ${Number(v.comments || 0).toLocaleString()}</span>
          <span class="meta-chip">${ICONS.clock} ${esc(v.duration)}</span>
          <code>${esc(v.bvid)}</code>
        </div>
        <div class="item-actions">
          <button class="btn btn-primary btn-sm" data-trans-url="${esc(v.url)}">${ICONS.play} Dịch</button>
          <a class="btn btn-outline btn-sm" href="${esc(v.url)}" target="_blank">${ICONS.link} Mở</a>
        </div>
      </div>`).join("") || `<div class="card">Không có kết quả.</div>`;

    list.querySelectorAll("[data-trans-url]").forEach((b) => {
      b.addEventListener("click", () => {
        switchTab("translate");
        startTranslate(b.dataset.transUrl, false);
      });
    });
  }

  // --- Tab 1: Monthly Solar+Lunar Calendar Planner & Interactive Topic Library ---
  const STATUS_CYCLE = ["planned", "scripted", "filmed", "published"];
  const STATUS_LABEL = { planned: "Kế hoạch", scripted: "Kịch bản", filmed: "Đã quay", published: "Đã đăng", skipped: "Bỏ qua" };
  const DAY_VI = { 1: "Thứ 2", 2: "Thứ 3", 3: "Thứ 4", 4: "Thứ 5", 5: "Thứ 6", 6: "Thứ 7", 7: "CN" };

  function pad2(n) { return String(n).padStart(2, "0"); }

  function fmtShortVnDate(iso) {
    if (!iso || iso.length < 10) return iso || "";
    const parts = iso.slice(0, 10).split("-");
    return parts.length === 3 ? `${parts[2]}/${parts[1]}` : iso;
  }

  function dotClassForStatus(st) {
    if (st === "published") return "dot-published";
    if (st === "scripted" || st === "filmed") return "dot-working";
    return "dot-planned";
  }

  function getPlanNaturalVn() {
    const el = document.getElementById("opt-plan-natural-vn");
    return el ? Boolean(el.checked) : true;
  }

  function switchTikTokSubtab(viewName) {
    state.tiktokView = viewName;
    document.querySelectorAll("#tab-tiktok .subtab").forEach((x) => {
      x.classList.toggle("active", x.dataset.subtab === viewName);
    });
    const mh = document.getElementById("month-header-bar");
    if (mh) mh.classList.toggle("hidden", viewName === "topics");
    document.getElementById("tiktok-calendar-wrap").classList.toggle("hidden", viewName !== "calendar");
    document.getElementById("tiktok-monthlist-wrap").classList.toggle("hidden", viewName !== "monthlist");
    document.getElementById("tiktok-topics-wrap").classList.toggle("hidden", viewName !== "topics");
    if (viewName === "topics") loadTopics();
    else if (viewName === "monthlist") renderMonthList();
    else if (state.monthPlanData) { renderMonthCalendarGrid(); renderSelectedDaySlots(); }
  }

  async function jumpToCalendarDate(isoDate) {
    if (!isoDate || isoDate.length < 10) return;
    const [y, m] = isoDate.slice(0, 10).split("-").map(Number);
    if (!y || !m) return;
    state.planYear = y;
    state.planMonth = m;
    state.selectedDate = isoDate.slice(0, 10);
    switchTikTokSubtab("calendar");
    switchTab("tiktok");
  }

  function applyMonthPlanData(data) {
    state.monthPlanData = data;
    state.planYear = data.year;
    state.planMonth = data.month;
    state.todayIso = data.today || state.todayIso;
    state.monthPlanCache[`${data.year}-${data.month}`] = data;

    const curPrefix = `${data.year}-${pad2(data.month)}-`;
    if (!state.selectedDate || !state.selectedDate.startsWith(curPrefix)) {
      state.selectedDate = (data.today && data.today.startsWith(curPrefix))
        ? data.today
        : `${data.year}-${pad2(data.month)}-01`;
    }

    document.getElementById("plan-month-title").textContent = `Tháng ${pad2(data.month)}/${data.year}`;
    document.querySelectorAll("#pace-pills .cal-pace-btn").forEach((p) => {
      p.classList.toggle("active", Number(p.dataset.pace) === data.pace);
    });

    renderMonthCalendarGrid();
    renderSelectedDaySlots();
    if (state.tiktokView === "monthlist") renderMonthList();
  }

  async function loadTikTokPlan(force = false) {
    try {
      const ck = (state.planYear && state.planMonth) ? `${state.planYear}-${state.planMonth}` : "";
      if (!force && ck && state.monthPlanCache[ck]) {
        applyMonthPlanData(state.monthPlanCache[ck]);
        return;
      }
      const qs = (state.planYear && state.planMonth)
        ? `?year=${state.planYear}&month=${state.planMonth}`
        : "";
      const data = await api(`/api/tiktok/plan/month${qs}`);
      applyMonthPlanData(data);
    } catch (err) {
      document.getElementById("tiktok-slots-list").innerHTML = `<div class="card">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  function renderMonthCalendarGrid() {
    const data = state.monthPlanData;
    const grid = document.getElementById("cal-cells");
    if (!data || !grid) return;

    const slotsByDate = {};
    (data.slots || []).forEach((s) => {
      if (!slotsByDate[s.date]) slotsByDate[s.date] = [];
      slotsByDate[s.date].push(s);
    });

    grid.innerHTML = (data.days || []).map((cell) => {
      const daySlots = slotsByDate[cell.date] || [];
      const isSel = cell.date === state.selectedDate;
      const lun = cell.lunar || {};
      const topicMini = daySlots.length ? daySlots[0].topic_code : "";
      const dotsHtml = daySlots.map((s) => `<span class="st-dot ${dotClassForStatus(s.status)}"></span>`).join("");

      return `
        <button type="button" class="cal-cell ${cell.outside ? "outside" : ""} ${cell.is_today ? "today" : ""} ${isSel ? "selected" : ""}" data-cal-iso="${esc(cell.date)}" data-cal-y="${cell.year}" data-cal-m="${cell.month}">
          <span class="cal-solar">${cell.day}</span>
          <span class="cal-lunar ${lun.is_special ? "special" : ""}">${esc(lun.label || "")}</span>
          <span class="cal-topic-mini">${esc(topicMini)}</span>
          <span class="dot-row">${dotsHtml}</span>
        </button>`;
    }).join("");

    grid.querySelectorAll(".cal-cell").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("light");
        const ny = Number(btn.dataset.calY);
        const nm = Number(btn.dataset.calM);
        state.selectedDate = btn.dataset.calIso;
        if (ny !== state.planYear || nm !== state.planMonth) {
          state.planYear = ny;
          state.planMonth = nm;
          loadTikTokPlan();
        } else {
          renderMonthCalendarGrid();
          renderSelectedDaySlots();
        }
      });
    });
  }

  function renderSelectedDaySlots() {
    const data = state.monthPlanData;
    const wrap = document.getElementById("tiktok-slots-list");
    if (!data || !wrap) return;

    const daySlots = (data.slots || []).filter((s) => s.date === state.selectedDate);
    if (!daySlots.length) {
      wrap.innerHTML = `<div class="card">Chưa có khung video cho ngày này.</div>`;
      return;
    }

    wrap.innerHTML = daySlots.map((s) => {
      const isToday = s.date === data.today;
      const badgeCls = s.status === "published" ? "badge-ok" : (s.status === "filmed" || s.status === "scripted" ? "badge-red-soft" : "badge-muted");
      const props = s.proposals || [];
      const runningJob = state.slotJobs[s.id];

      let propsHtml = "";
      if (runningJob) {
        propsHtml = `
          <div class="prop-progress">
            <span class="spinner"></span>
            <span>${esc(runningJob.progress || "Đang săn & dịch 3 video Bilibili...")}</span>
          </div>`;
      } else if (props.length) {
        propsHtml = `
          <div class="prop-box">
            <div class="prop-box-head">
              <span>${props.length} bản dịch đề xuất</span>
              <button class="btn btn-outline btn-sm" type="button" data-gen-slot="${s.id}" data-gen-replace="1" style="padding:4px 8px;font-size:11px;">
                ${ICONS.refresh} Đổi 3 bản khác
              </button>
            </div>
            ${props.map((p, idx) => `
              <div class="prop-item ${p.selected ? "prop-selected" : ""}">
                <div class="prop-item-top">
                  <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
                    <span class="badge ${p.selected ? "badge-ok" : "badge-red-soft"}">${p.selected ? `${ICONS.check} Đã chọn quay` : `Bản ${idx + 1}`}</span>
                    ${p.from_kho ? `<span class="badge badge-muted">Từ Kho</span>` : ""}
                  </div>
                  <span class="card-sub">${Number(p.views || 0) > 0 ? `${Number(p.views).toLocaleString()} view` : esc((p.platform || "").toUpperCase())}${p.duration ? ` · ${esc(p.duration)}` : ""}</span>
                </div>
                <div class="prop-title">${esc(p.title_vi)}</div>
                <div class="item-actions" style="margin-top:6px;">
                  <button class="btn btn-primary btn-sm" type="button" data-read-sk="${esc(s.slot_key)}" data-read-bv="${esc(p.bvid)}" data-read-sid="${s.id}">${ICONS.doc} Đọc</button>
                  <button class="btn btn-outline btn-sm" type="button" data-send-sk="${esc(s.slot_key)}" data-send-bv="${esc(p.bvid)}">${ICONS.send} Gửi .docx</button>
                  ${p.selected ? "" : `<button class="btn btn-soft-red btn-sm" type="button" data-sel-sid="${s.id}" data-sel-bv="${esc(p.bvid)}">${ICONS.check} Chọn quay</button>`}
                </div>
              </div>`).join("")}
          </div>`;
      }

      return `
        <div class="item-card ${isToday ? "today-card" : ""}">
          <div class="item-top">
            <span class="badge badge-red-soft">${esc(s.stage)} · Slot #${s.slot_index}</span>
            <span class="badge ${badgeCls}">${STATUS_LABEL[s.status] || s.status}</span>
          </div>
          <div class="item-title">[${esc(s.topic_code)}] ${esc(s.topic_name)}</div>
          <div class="item-meta">
            ${s.keyword_zh ? `<code>${esc(s.keyword_zh)}</code>` : ""}
          </div>
          <div class="item-actions">
            <button class="btn btn-soft-red btn-sm" type="button" data-cycle-id="${s.id}" data-cur="${esc(s.status)}">${ICONS.refresh} Trạng thái</button>
            ${s.keyword_zh ? `<button class="btn btn-outline btn-sm" type="button" data-copy="${esc(s.keyword_zh)}">${ICONS.copy} Copy Trung</button>` : ""}
            ${(!props.length && !runningJob && s.keyword_zh) ? `<button class="btn btn-primary btn-sm" type="button" data-gen-slot="${s.id}" data-gen-replace="0">${ICONS.spark} Tạo 3 bản dịch</button>` : ""}
          </div>
          ${propsHtml}
        </div>`;
    }).join("");

    wrap.querySelectorAll("[data-cycle-id]").forEach((b) => {
      b.addEventListener("click", async () => {
        const sid = Number(b.dataset.cycleId);
        const prevSt = b.dataset.cur;
        const curIdx = STATUS_CYCLE.indexOf(prevSt);
        const nextSt = STATUS_CYCLE[(curIdx + 1) % STATUS_CYCLE.length];
        // Instant optimistic UI update (0ms)
        const targetSlot = (state.monthPlanData && state.monthPlanData.slots || []).find((x) => x.id === sid);
        if (targetSlot) {
          targetSlot.status = nextSt;
          renderMonthCalendarGrid();
          renderSelectedDaySlots();
        }
        haptic("light");
        toast(STATUS_LABEL[nextSt]);
        try {
          await api(`/api/tiktok/slot/${sid}/status`, { method: "POST", body: JSON.stringify({ status: nextSt }) });
        } catch (err) {
          if (targetSlot) {
            targetSlot.status = prevSt;
            renderMonthCalendarGrid();
            renderSelectedDaySlots();
          }
          toast(`Lỗi: ${err.message}`);
        }
      });
    });
    wrap.querySelectorAll("[data-copy]").forEach((b) => {
      b.addEventListener("click", () => copyText(b.dataset.copy));
    });
    wrap.querySelectorAll("[data-gen-slot]").forEach((b) => {
      b.addEventListener("click", () => startSlotProposals(Number(b.dataset.genSlot), b.dataset.genReplace === "1"));
    });
    wrap.querySelectorAll("[data-read-sk]").forEach((b) => {
      b.addEventListener("click", () => openProposalReader(b.dataset.readSk, b.dataset.readBv, Number(b.dataset.readSid)));
    });
    wrap.querySelectorAll("[data-send-sk]").forEach((b) => {
      b.addEventListener("click", () => sendProposalDocx(b.dataset.sendSk, b.dataset.sendBv, b));
    });
    wrap.querySelectorAll("[data-sel-sid]").forEach((b) => {
      b.addEventListener("click", () => selectProposal(Number(b.dataset.selSid), b.dataset.selBv));
    });
  }

  function renderMonthList() {
    const data = state.monthPlanData;
    const box = document.getElementById("tiktok-monthlist-body");
    if (!data || !box) return;

    const lunarByDate = {};
    (data.days || []).forEach((d) => { lunarByDate[d.date] = d.lunar; });

    const slots = (data.slots || []).filter((s) => {
      return state.monthStageFilter === "all" || s.stage === state.monthStageFilter;
    });

    if (!slots.length) {
      box.innerHTML = `<div class="card">Không có bài nào trong giai đoạn này.</div>`;
      return;
    }

    box.innerHTML = slots.map((s) => {
      const lun = lunarByDate[s.date];
      const lunStr = lun ? `${lun.day}/${lun.month} ÂL` : "";
      const hasSel = (s.proposals || []).some((p) => p.selected);
      return `
        <div class="ml-row" data-jump-date="${esc(s.date)}">
          <div style="min-width:0;flex:1;">
            <div class="ml-meta">
              <span class="ml-date">${fmtShortVnDate(s.date)}</span>
              ${lunStr ? `<span>(${esc(lunStr)})</span>` : ""}
              <span>· ${DAY_VI[s.weekday] || ""}</span>
              <span class="badge badge-red-soft" style="padding:1px 6px;font-size:10px;">${esc(s.stage)}</span>
              ${hasSel ? `<span class="badge badge-ok" style="padding:1px 6px;font-size:10px;">✓ Chọn quay</span>` : ""}
            </div>
            <div class="ml-title">[${esc(s.topic_code)}] ${esc(s.topic_name)}</div>
          </div>
          <span class="st-dot ${dotClassForStatus(s.status)}" style="width:8px;height:8px;flex-shrink:0;"></span>
        </div>`;
    }).join("");

    box.querySelectorAll("[data-jump-date]").forEach((row) => {
      row.addEventListener("click", () => {
        haptic("light");
        state.selectedDate = row.dataset.jumpDate;
        switchTikTokSubtab("calendar");
      });
    });
  }

  async function startSlotProposals(slotId, replace = false) {
    haptic("medium");
    const naturalVn = getPlanNaturalVn();
    state.slotJobs[slotId] = { jobId: null, progress: "Đang khởi chạy..." };
    renderSelectedDaySlots();
    try {
      const resp = await api(`/api/tiktok/slot/${slotId}/proposals/generate`, {
        method: "POST",
        body: JSON.stringify({ replace, natural_vn: naturalVn }),
      });
      trackSlotProposalJob(slotId, resp.job_id);
    } catch (err) {
      delete state.slotJobs[slotId];
      toast(`Lỗi: ${err.message}`);
      renderSelectedDaySlots();
    }
  }

  function trackSlotProposalJob(slotId, jobId) {
    state.slotJobs[slotId] = { jobId, progress: "Đang săn Top 3 video Bilibili..." };
    renderSelectedDaySlots();
    pollJob(jobId, (job) => {
      if (job.status === "queued" || job.status === "running") {
        state.slotJobs[slotId] = { jobId, progress: job.progress || "Đang dịch 3 bản..." };
        renderSelectedDaySlots();
      } else if (job.status === "done") {
        delete state.slotJobs[slotId];
        state.channelVideosCache = {};
        state.monthPlanCache = {};
        haptic("medium");
        toast("Đã tạo xong 3 bản dịch & lưu vào Kho!");
        loadStatus();
        loadTikTokPlan(true);
      } else {
        delete state.slotJobs[slotId];
        toast(`Lỗi: ${job.error || "Tạo 3 bản dịch thất bại"}`);
        loadTikTokPlan(true);
      }
    });
  }

  document.getElementById("btn-prepare-today").addEventListener("click", async () => {
    const btn = document.getElementById("btn-prepare-today");
    btn.disabled = true;
    try {
      const naturalVn = getPlanNaturalVn();
      const resp = await api("/api/tiktok/proposals/prepare-today", {
        method: "POST",
        body: JSON.stringify({ natural_vn: naturalVn }),
      });
      if (state.todayIso) {
        const [ty, tm] = state.todayIso.split("-").map(Number);
        state.planYear = ty;
        state.planMonth = tm;
        state.selectedDate = state.todayIso;
      }
      if (!resp.started_count) {
        toast("Các video Hôm nay đã có sẵn 3 bản dịch!");
        loadTikTokPlan();
      } else {
        toast(`Đang tạo sẵn 3 bản dịch cho ${resp.started_count} slot Hôm nay...`);
        await loadTikTokPlan();
        (resp.jobs || []).forEach((j) => trackSlotProposalJob(j.slot_id, j.job_id));
      }
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  async function selectProposal(slotId, bvid) {
    try {
      await api(`/api/tiktok/slot/${slotId}/proposals/${encodeURIComponent(bvid)}/select`, { method: "POST" });
      state.channelVideosCache = {};
      // Instant local cache update (0ms)
      const targetSlot = (state.monthPlanData && state.monthPlanData.slots || []).find((x) => x.id === slotId);
      if (targetSlot) {
        (targetSlot.proposals || []).forEach((p) => { p.selected = (p.bvid === bvid || p.cache_key === bvid); });
        if (targetSlot.status === "planned") targetSlot.status = "scripted";
        renderMonthCalendarGrid();
        renderSelectedDaySlots();
      } else {
        state.monthPlanCache = {};
        loadTikTokPlan(true);
      }
      haptic("medium");
      toast("Đã chọn bài này để quay & đồng bộ Kho!");
      closeReaderModal();
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    }
  }

  async function sendProposalDocx(slotKey, bvid, btnEl = null) {
    if (btnEl) btnEl.disabled = true;
    try {
      await api(`/api/tiktok/proposals/${encodeURIComponent(slotKey)}/${encodeURIComponent(bvid)}/send`, { method: "POST" });
      haptic("medium");
      toast("Đã gửi file .docx vào Telegram!");
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  function closeReaderModal() {
    document.getElementById("reader-modal").classList.add("hidden");
  }
  document.getElementById("btn-reader-close").addEventListener("click", closeReaderModal);
  document.getElementById("reader-modal").addEventListener("click", (e) => {
    if (e.target && e.target.id === "reader-modal") closeReaderModal();
  });

  async function openProposalReader(slotKey, bvid, slotId) {
    const modal = document.getElementById("reader-modal");
    const titleEl = document.getElementById("reader-title");
    const bodyEl = document.getElementById("reader-body");
    const footEl = document.getElementById("reader-foot");
    modal.classList.remove("hidden");
    titleEl.textContent = "Đang tải bài viết...";
    bodyEl.innerHTML = `<div style="display:flex;align-items:center;gap:10px;"><span class="spinner"></span><b>Đang mở bản dịch...</b></div>`;
    footEl.innerHTML = "";
    try {
      const p = await api(`/api/tiktok/proposals/${encodeURIComponent(slotKey)}/${encodeURIComponent(bvid)}`);
      titleEl.textContent = p.title_vi || bvid;
      const cleanArticle = String(p.content_md || "").replace(/^#+\s*/gm, "").trim();
      bodyEl.innerHTML = `
        <div class="item-meta" style="margin-top:0;">
          <span>${esc(p.author || "Bilibili")}</span>
          ${Number(p.views || 0) > 0 ? `<span>${Number(p.views).toLocaleString()} view</span>` : ""}
          ${p.duration ? `<span>${esc(p.duration)}</span>` : ""}
          ${p.url ? `<a href="${esc(p.url)}" target="_blank" style="color:var(--red);font-weight:700;">Link gốc</a>` : ""}
        </div>
        <div class="reader-article">${esc(cleanArticle)}</div>`;
      footEl.innerHTML = `
        <button class="btn btn-outline btn-sm" id="btn-reader-copy" type="button">${ICONS.copy} Copy bài</button>
        <button class="btn btn-soft-red btn-sm" id="btn-reader-send" type="button">${ICONS.send} Gửi .docx</button>
        <button class="btn btn-primary btn-sm" id="btn-reader-select" type="button">${ICONS.check} ${p.selected ? "Đã chọn" : "Chọn quay"}</button>`;
      document.getElementById("btn-reader-copy").onclick = () => copyText(`${p.title_vi}\n\n${cleanArticle}`);
      const sendB = document.getElementById("btn-reader-send");
      sendB.onclick = () => sendProposalDocx(slotKey, bvid, sendB);
      document.getElementById("btn-reader-select").onclick = () => selectProposal(slotId, bvid);
    } catch (err) {
      bodyEl.innerHTML = `<div style="color:var(--red);">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  document.getElementById("btn-month-prev").addEventListener("click", () => {
    haptic("light");
    if (!state.planYear || !state.planMonth) return;
    state.planMonth--;
    if (state.planMonth < 1) { state.planMonth = 12; state.planYear--; }
    state.selectedDate = `${state.planYear}-${pad2(state.planMonth)}-01`;
    loadTikTokPlan();
  });
  document.getElementById("btn-month-now").addEventListener("click", () => {
    haptic("light");
    state.planYear = 0;
    state.planMonth = 0;
    state.selectedDate = state.todayIso || "";
    loadTikTokPlan();
  });
  document.getElementById("btn-month-next").addEventListener("click", () => {
    haptic("light");
    if (!state.planYear || !state.planMonth) return;
    state.planMonth++;
    if (state.planMonth > 12) { state.planMonth = 1; state.planYear++; }
    state.selectedDate = `${state.planYear}-${pad2(state.planMonth)}-01`;
    loadTikTokPlan();
  });

  document.querySelectorAll("#pace-pills .cal-pace-btn").forEach((p) => {
    p.addEventListener("click", async () => {
      const pace = Number(p.dataset.pace);
      haptic("light");
      await api("/api/tiktok/pace", {
        method: "POST",
        body: JSON.stringify({
          videos_per_day: pace,
          rebuild_next_week: true,
          year: state.planYear || 0,
          month: state.planMonth || 0,
        }),
      });
      state.monthPlanCache = {};
      toast(`${pace} bài/ngày`);
      loadTikTokPlan(true);
    });
  });

  document.querySelectorAll("#month-stage-filters [data-stage]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      state.monthStageFilter = btn.dataset.stage || "all";
      document.querySelectorAll("#month-stage-filters [data-stage]").forEach((x) => {
        x.classList.toggle("active", x === btn);
      });
      renderMonthList();
    });
  });

  // --- Interactive Kho Chủ Đề (Bilingual Chinese/Vietnamese Table + Real Search Expansion) ---
  async function loadTopics(force = false) {
    if (state.topicsLoaded && !force) {
      renderTopics();
      return;
    }
    const list = document.getElementById("tiktok-topics-list");
    list.innerHTML = `<div class="card" style="display:flex;align-items:center;gap:10px;"><span class="spinner"></span><b>Đang tải kho chủ đề...</b></div>`;
    try {
      const data = await api("/api/tiktok/topics");
      state.topicsData = data.topics || [];
      state.cloudPersistence = Boolean(data.cloud_persistence);
      state.topicsLoaded = true;
      renderTopics();
    } catch (err) {
      list.innerHTML = `<div class="card">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  function renderTopics() {
    const q = (document.getElementById("topics-search").value || "").trim().toLowerCase();
    const list = document.getElementById("tiktok-topics-list");

    const filtered = state.topicsData.filter((t) => {
      if (!q) return true;
      if (t.name_vi.toLowerCase().includes(q) || t.code.toLowerCase().includes(q) || t.stage.toLowerCase().includes(q)) return true;
      return (t.keywords || []).some((k) => k.keyword_zh.toLowerCase().includes(q) || k.meaning_vi.toLowerCase().includes(q));
    });

    if (!filtered.length) {
      list.innerHTML = `<div class="card">Không tìm thấy chủ đề phù hợp.</div>`;
      return;
    }

    list.innerHTML = filtered.map((t) => {
      const isOpen = state.openTopicCode === t.code;
      const kws = t.keywords || [];
      const activeFilter = state.topicFilter[t.code] || "all";
      const customCount = kws.filter((k) => k.is_custom).length;

      let bodyHtml = "";
      if (isOpen) {
        const visibleKws = kws.filter((k) => {
          if (activeFilter === "why") return k.question_type.toUpperCase().startsWith("WHY");
          if (activeFilter === "how") return !k.question_type.toUpperCase().startsWith("WHY");
          if (activeFilter === "custom") return k.is_custom;
          return true;
        });

        const rowsHtml = visibleKws.map((k) => {
          const isWhy = k.question_type.toUpperCase().startsWith("WHY");
          return `
            <div class="kw-row ${k.is_custom ? "kw-custom" : ""}">
              <div class="kw-text">
                <div class="kw-zh">${esc(k.keyword_zh)}</div>
                <div class="kw-vi">${esc(k.meaning_vi)}</div>
                <div class="kw-tags">
                  <span class="kw-tag ${isWhy ? "kw-tag-why" : "kw-tag-how"}">${isWhy ? "WHY?" : "HOW?"}</span>
                  ${k.is_custom ? `<span class="kw-tag kw-tag-src">${esc(k.source)}</span>` : ""}
                </div>
              </div>
              <div class="kw-btns">
                <button class="kw-copy-btn" type="button" data-copy-kw="${esc(k.keyword_zh)}">${ICONS.copy}<span>Copy</span></button>
                ${k.is_custom ? `<button class="kw-del-btn" type="button" data-del-topic="${esc(t.code)}" data-del-id="${esc(k.id)}" aria-label="Xóa">${ICONS.trash}</button>` : ""}
              </div>
            </div>`;
        }).join("") || `<div style="padding:12px;text-align:center;color:var(--hint);font-size:12.5px;">Chưa có từ khóa ở mục này.</div>`;

        bodyHtml = `
          <div class="topic-body">
            <div class="kw-expand-box">
              <input type="text" id="seed-input-${esc(t.code)}" placeholder="Nhập từ khóa (Việt hoặc Trung)..." />
              <div class="kw-expand-actions">
                <button class="btn btn-primary btn-sm" type="button" data-expand-topic="${esc(t.code)}">
                  ${ICONS.spark}<span>Nhận thêm ý tưởng</span>
                </button>
                <button class="btn btn-outline btn-sm" type="button" data-add-topic="${esc(t.code)}">
                  ${ICONS.plus}<span>Lưu từ</span>
                </button>
              </div>
            </div>

            <div class="kw-filter-bar">
              <button class="kw-filter-btn ${activeFilter === "all" ? "active" : ""}" data-ftopic="${esc(t.code)}" data-fval="all">Tất cả (${kws.length})</button>
              <button class="kw-filter-btn ${activeFilter === "why" ? "active" : ""}" data-ftopic="${esc(t.code)}" data-fval="why">WHY?</button>
              <button class="kw-filter-btn ${activeFilter === "how" ? "active" : ""}" data-ftopic="${esc(t.code)}" data-fval="how">HOW?</button>
              ${customCount ? `<button class="kw-filter-btn ${activeFilter === "custom" ? "active" : ""}" data-ftopic="${esc(t.code)}" data-fval="custom">Mới (${customCount})</button>` : ""}
            </div>

            <div class="kw-table">${rowsHtml}</div>
          </div>`;
      }

      return `
        <div class="topic-card ${isOpen ? "open" : ""}">
          <button class="topic-head" type="button" data-toggle-topic="${esc(t.code)}">
            <div class="topic-head-left">
              <div class="topic-head-title">[${esc(t.code)}] ${esc(t.name_vi)}</div>
              <div class="topic-head-badges">
                <span class="badge badge-red-soft">${esc(t.stage)}</span>
                <span class="badge badge-muted">${kws.length} câu hỏi</span>
                ${customCount ? `<span class="badge badge-ok">+${customCount} mới</span>` : ""}
              </div>
            </div>
            <span class="topic-chevron">${ICONS.chev}</span>
          </button>
          ${bodyHtml}
        </div>`;
    }).join("");

    // Bind topic toggle
    list.querySelectorAll("[data-toggle-topic]").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("light");
        const code = btn.dataset.toggleTopic;
        state.openTopicCode = state.openTopicCode === code ? null : code;
        renderTopics();
      });
    });

    // Bind filter buttons
    list.querySelectorAll("[data-ftopic]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.topicFilter[btn.dataset.ftopic] = btn.dataset.fval;
        renderTopics();
      });
    });

    // Bind copy buttons
    list.querySelectorAll("[data-copy-kw]").forEach((btn) => {
      btn.addEventListener("click", () => copyText(btn.dataset.copyKw));
    });

    // Bind "Nhận thêm ý tưởng" (Bilibili + Baidu Suggest + Gemini)
    list.querySelectorAll("[data-expand-topic]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.expandTopic;
        const inp = document.getElementById(`seed-input-${code}`);
        const seed = inp ? inp.value.trim() : "";
        haptic("medium");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner spinner-white"></span><span>Đang săn từ khóa...</span>`;
        try {
          const resp = await api(`/api/tiktok/topics/${encodeURIComponent(code)}/expand`, {
            method: "POST",
            body: JSON.stringify({ seed, count: 8 }),
          });
          const topic = state.topicsData.find((x) => x.code === code);
          if (topic && Array.isArray(resp.added) && resp.added.length) {
            topic.keywords = resp.added.concat(topic.keywords || []);
            state.topicFilter[code] = "all";
          }
          toast(`Đã thêm ${resp.added_count} ý tưởng mới${resp.cloud_persistence ? " (đã lưu Cloud)" : ""}!`);
          renderTopics();
        } catch (err) {
          toast(`Lỗi: ${err.message}`);
          renderTopics();
        }
      });
    });

    // Bind "Lưu từ" (Add 1 custom keyword + auto translate)
    list.querySelectorAll("[data-add-topic]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.addTopic;
        const inp = document.getElementById(`seed-input-${code}`);
        const text = inp ? inp.value.trim() : "";
        if (!text) { toast("Nhập từ khóa trước."); return; }
        haptic("light");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span>`;
        try {
          const resp = await api(`/api/tiktok/topics/${encodeURIComponent(code)}/keywords`, {
            method: "POST",
            body: JSON.stringify({ text }),
          });
          const topic = state.topicsData.find((x) => x.code === code);
          if (topic && resp.item) {
            topic.keywords = [resp.item].concat(topic.keywords || []);
          }
          toast("Đã lưu vĩnh viễn!");
          renderTopics();
        } catch (err) {
          toast(`Lỗi: ${err.message}`);
          renderTopics();
        }
      });
    });

    // Bind delete custom keyword
    list.querySelectorAll("[data-del-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.delTopic;
        const kwId = btn.dataset.delId;
        btn.disabled = true;
        try {
          await api(`/api/tiktok/topics/${encodeURIComponent(code)}/keywords/${encodeURIComponent(kwId)}`, { method: "DELETE" });
          const topic = state.topicsData.find((x) => x.code === code);
          if (topic) topic.keywords = (topic.keywords || []).filter((k) => k.id !== kwId);
          toast("Đã xóa.");
          renderTopics();
        } catch (err) {
          toast(`Lỗi: ${err.message}`);
          btn.disabled = false;
        }
      });
    });
  }

  document.getElementById("topics-search").addEventListener("input", () => renderTopics());

  document.querySelectorAll("#tab-tiktok .subtab").forEach((b) => {
    b.addEventListener("click", () => {
      haptic("light");
      switchTikTokSubtab(b.dataset.subtab || "calendar");
    });
  });

  document.querySelectorAll("#lib-subtabs .subtab").forEach((b) => {
    b.addEventListener("click", () => {
      haptic("light");
      state.libMode = b.dataset.libtab || "channels";
      document.querySelectorAll("#lib-subtabs .subtab").forEach((x) => x.classList.toggle("active", x === b));
      const isCh = state.libMode === "channels";
      document.getElementById("channels-list").classList.toggle("hidden", !isCh);
      document.getElementById("channels-filter-bar").classList.toggle("hidden", !isCh);
      document.getElementById("history-source-bar").classList.toggle("hidden", isCh);
      document.getElementById("history-list").classList.toggle("hidden", isCh);
      loadLibraryView();
    });
  });

  document.querySelectorAll("#history-source-bar [data-hist-src]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      state.historySourceFilter = btn.dataset.histSrc || "";
      document.querySelectorAll("#history-source-bar [data-hist-src]").forEach((x) => {
        x.classList.toggle("active", x === btn);
      });
      loadHistory();
    });
  });

  // --- Attach Kho Article to Calendar Date Modal ---
  function openAttachModal(cacheKey, titleVi) {
    state.attachTarget = { cacheKey, titleVi };
    document.getElementById("attach-article-title").textContent = titleVi || cacheKey;
    const dateInp = document.getElementById("attach-date-input");
    dateInp.value = state.selectedDate || state.todayIso || new Date().toISOString().slice(0, 10);
    document.getElementById("attach-modal").classList.remove("hidden");
  }

  function closeAttachModal() {
    document.getElementById("attach-modal").classList.add("hidden");
    state.attachTarget = null;
  }

  document.getElementById("btn-attach-close").addEventListener("click", closeAttachModal);
  document.getElementById("btn-attach-cancel").addEventListener("click", closeAttachModal);
  document.getElementById("attach-modal").addEventListener("click", (e) => {
    if (e.target && e.target.id === "attach-modal") closeAttachModal();
  });
  document.getElementById("btn-attach-confirm").addEventListener("click", async () => {
    if (!state.attachTarget) return;
    const dt = (document.getElementById("attach-date-input").value || "").trim();
    if (!dt) { toast("Hãy chọn ngày trên lịch."); return; }
    const btn = document.getElementById("btn-attach-confirm");
    btn.disabled = true;
    try {
      const resp = await api("/api/tiktok/slot/attach-article", {
        method: "POST",
        body: JSON.stringify({ cache_key: state.attachTarget.cacheKey, scheduled_date: dt, slot_index: 1, auto_select: true }),
      });
      state.channelVideosCache = {};
      state.monthPlanCache = {};
      haptic("medium");
      closeAttachModal();
      toast(`Đã gắn vào lịch ngày ${fmtShortVnDate(resp.scheduled_date)}!`);
      loadLibraryView();
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  document.querySelectorAll("#channels-filter-bar [data-ch-tab-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      state.channelsTabFilter = btn.dataset.chTabFilter || "all";
      document.querySelectorAll("#channels-filter-bar [data-ch-tab-filter]").forEach((x) => {
        x.classList.toggle("active", x === btn);
      });
      renderChannels();
    });
  });

  function loadLibraryView() {
    if (state.libMode === "channels") loadChannels();
    else loadHistory();
  }

  // --- Tab 4: Library & System ---
  async function loadStatus() {
    try {
      const s = await api("/api/status");
      document.getElementById("header-status").innerHTML = `<span class="badge-header">${s.dedup_total} video</span>`;
      document.getElementById("system-pills").innerHTML = `
        <span class="badge ${s.gemini_ready ? "badge-ok" : "badge-err"}">${ICONS.shield} Gemini</span>
        <span class="badge ${s.groq_ready ? "badge-ok" : "badge-warn"}">${ICONS.shield} Groq</span>
        <span class="badge ${s.dedup_cloud_ready ? "badge-ok" : "badge-warn"}">${ICONS.shield} Lưu trùng Cloud</span>
        <span class="badge ${s.bilibili_cookies_ready ? "badge-ok" : "badge-warn"}">${ICONS.shield} Bilibili</span>`;
      const plats = ["bilibili", "douyin", "youtube", "tiktok", "facebook"];
      document.getElementById("platform-stats").innerHTML = plats.map((p) => `
        <div class="stat-tile">
          <div class="stat-num">${(s.dedup_by_platform || {})[p] || 0}</div>
          <div class="stat-lbl">${p}</div>
        </div>`).join("") + `<div class="stat-tile"><div class="stat-num">${s.dedup_total}</div><div class="stat-lbl">Tổng</div></div>`;
    } catch (_) {}
  }

  async function openSavedArticleReader(cacheKey) {
    const modal = document.getElementById("reader-modal");
    const titleEl = document.getElementById("reader-title");
    const bodyEl = document.getElementById("reader-body");
    const footEl = document.getElementById("reader-foot");
    modal.classList.remove("hidden");
    titleEl.textContent = "Đang tải bài viết...";
    bodyEl.innerHTML = `<div style="display:flex;align-items:center;gap:10px;"><span class="spinner"></span><b>Đang mở bài dịch...</b></div>`;
    footEl.innerHTML = "";
    try {
      const a = await api(`/api/articles/${encodeURIComponent(cacheKey)}`);
      titleEl.textContent = a.title_vi || cacheKey;
      const cleanArticle = String(a.content_md || "").replace(/^#+\s*/gm, "").trim();
      bodyEl.innerHTML = `
        <div class="item-meta" style="margin-top:0;">
          <span class="badge badge-red-soft">${esc((a.platform || "").toUpperCase())}</span>
          ${a.author ? `<span>${esc(a.author)}</span>` : ""}
          ${a.views ? `<span>${Number(a.views).toLocaleString()} view</span>` : ""}
          ${a.url ? `<a href="${esc(a.url)}" target="_blank" style="color:var(--red);font-weight:700;">Link gốc</a>` : ""}
        </div>
        <div class="reader-article">${esc(cleanArticle)}</div>`;
      footEl.innerHTML = `
        <button class="btn btn-outline btn-sm" id="btn-reader-copy" type="button">${ICONS.copy} Copy bài</button>
        <button class="btn btn-soft-red btn-sm" id="btn-reader-attach" type="button">${ICONS.plus} ${a.scheduled_date ? `Lịch ${fmtShortVnDate(a.scheduled_date)}` : "Gắn lịch"}</button>
        <button class="btn btn-primary btn-sm" id="btn-reader-resend" type="button">${ICONS.send} Gửi Telegram</button>`;
      document.getElementById("btn-reader-copy").onclick = () => copyText(`${a.title_vi}\n\n${cleanArticle}`);
      document.getElementById("btn-reader-attach").onclick = () => {
        closeReaderModal();
        if (a.scheduled_date) {
          jumpToCalendarDate(a.scheduled_date);
        } else {
          openAttachModal(cacheKey, a.title_vi || cacheKey);
        }
      };
      const sendB = document.getElementById("btn-reader-resend");
      sendB.onclick = () => resendToTelegram(cacheKey, sendB);
    } catch (err) {
      bodyEl.innerHTML = `<div style="color:var(--red);">${esc(err.message)}</div>`;
    }
  }

  function formatViews(n) {
    const num = Number(n || 0);
    if (num >= 1000000) return `${(num / 1000000).toFixed(1).replace(/\.0$/, "")}M`;
    if (num >= 1000) return `${(num / 1000).toFixed(1).replace(/\.0$/, "")}K`;
    return String(num);
  }

  async function fetchChannelVideos(channelKey, force = false) {
    if (!force && state.channelVideosCache[channelKey]) return;
    state.channelLoading[channelKey] = true;
    delete state.channelError[channelKey];
    renderChannels();
    try {
      const data = await api(`/api/channels/videos?channel_key=${encodeURIComponent(channelKey)}&sort=time&filter=all`);
      state.channelVideosCache[channelKey] = data;
    } catch (err) {
      state.channelError[channelKey] = err.message || "Không tải được danh sách video.";
    } finally {
      state.channelLoading[channelKey] = false;
      renderChannels();
    }
  }

  function renderMarkdownToHtml(md) {
    const lines = String(md || "").split(/\r?\n/);
    let htmlOut = "";
    let inUl = false;
    const inlineFmt = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    for (const raw of lines) {
      const line = raw.trim();
      if (!line || line === "---") {
        if (inUl) { htmlOut += "</ul>"; inUl = false; }
        continue;
      }
      if (line.startsWith("## ") || line.startsWith("# ")) {
        if (inUl) { htmlOut += "</ul>"; inUl = false; }
        htmlOut += `<h2>${inlineFmt(line.replace(/^#+\s*/, ""))}</h2>`;
      } else if (line.startsWith("### ")) {
        if (inUl) { htmlOut += "</ul>"; inUl = false; }
        htmlOut += `<h3>${inlineFmt(line.replace(/^#+\s*/, ""))}</h3>`;
      } else if (line.startsWith("- ") || line.startsWith("* ")) {
        if (!inUl) { htmlOut += "<ul>"; inUl = true; }
        htmlOut += `<li>${inlineFmt(line.slice(2).trim())}</li>`;
      } else {
        if (inUl) { htmlOut += "</ul>"; inUl = false; }
        htmlOut += `<p>${inlineFmt(line)}</p>`;
      }
    }
    if (inUl) htmlOut += "</ul>";
    return htmlOut;
  }

  async function startChannelAnalyze(channelKey, opts = {}) {
    if (!channelKey) return;
    if (state.channelAnalyzeJobs[channelKey]) {
      toast("Kênh này đang được phân tích...");
      return;
    }
    const plat = String(opts.platform || "").toLowerCase();
    const totalScanned = Number(opts.totalScanned || 0);
    const forceRescan = Boolean(opts.forceRescan);

    // Protect Apify credit if an unscanned Douyin single-video channel triggers full channel scan
    if (plat === "douyin" && (!totalScanned || forceRescan)) {
      const ok = await confirmDialog(
        "Kênh Douyin này chưa được quét toàn bộ. Phân tích sẽ tự quét kênh qua Apify (~$3 cho tối đa 1000 video trong gói $5 free/tháng) rồi gửi Gemini lập báo cáo.\n\nBạn có muốn tiếp tục không?"
      );
      if (!ok) return;
    }

    haptic("medium");
    state.channelAnalyzeJobs[channelKey] = {
      jobId: null,
      progress: totalScanned > 0 && !forceRescan ? "Đang gửi dữ liệu kênh sang Gemini..." : "Đang quét toàn bộ kênh & gửi Gemini...",
    };
    renderScanQueue();
    updateScanResultAnalyzeBtn();
    renderChannels();

    try {
      const resp = await api("/api/channels/analyze", {
        method: "POST",
        body: JSON.stringify({ channel_key: channelKey, force_rescan: forceRescan }),
      });
      state.channelAnalyzeJobs[channelKey].jobId = resp.job_id;
      pollJob(resp.job_id, (job) => {
        if (job.status === "queued" || job.status === "running") {
          state.channelAnalyzeJobs[channelKey] = { jobId: resp.job_id, progress: job.progress || "Đang phân tích..." };
          renderScanQueue();
          updateScanResultAnalyzeBtn();
          renderChannels();
        } else if (job.status === "done") {
          const r = job.result || {};
          delete state.channelAnalyzeJobs[channelKey];
          state.channelHasReport[channelKey] = true;
          delete state.channelVideosCache[channelKey];
          const cachedCh = state.channelsCache.find((x) => x.channel_key === channelKey);
          if (cachedCh) {
            cachedCh.has_report = true;
            if (r.total_videos_scanned) cachedCh.total_videos_scanned = Math.max(cachedCh.total_videos_scanned || 0, r.total_videos_scanned);
            if (r.channel_name) cachedCh.channel_name = r.channel_name;
          }
          haptic("medium");
          toast("Đã hoàn tất Báo cáo phân tích kênh!");
          renderScanQueue();
          updateScanResultAnalyzeBtn();
          renderChannels();
        } else {
          delete state.channelAnalyzeJobs[channelKey];
          toast(`Lỗi phân tích: ${job.error || "Thất bại"}`);
          renderScanQueue();
          updateScanResultAnalyzeBtn();
          renderChannels();
        }
      });
    } catch (err) {
      delete state.channelAnalyzeJobs[channelKey];
      toast(`Lỗi: ${err.message}`);
      renderScanQueue();
      updateScanResultAnalyzeBtn();
      renderChannels();
    }
  }

  async function sendChannelReportDocx(channelKey, btnEl = null) {
    if (btnEl) btnEl.disabled = true;
    try {
      await api("/api/channels/report/send", { method: "POST", body: JSON.stringify({ channel_key: channelKey }) });
      haptic("medium");
      toast("Đã gửi file báo cáo .docx vào Telegram!");
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  async function openChannelReportReader(channelKey) {
    const modal = document.getElementById("reader-modal");
    const titleEl = document.getElementById("reader-title");
    const bodyEl = document.getElementById("reader-body");
    const footEl = document.getElementById("reader-foot");
    modal.classList.remove("hidden");
    titleEl.textContent = "Đang tải báo cáo...";
    bodyEl.innerHTML = `<div style="display:flex;align-items:center;gap:10px;"><span class="spinner"></span><b>Đang mở báo cáo phân tích kênh...</b></div>`;
    footEl.innerHTML = "";
    try {
      const rep = await api(`/api/channels/report?channel_key=${encodeURIComponent(channelKey)}`);
      const m = rep.metrics || {};
      titleEl.textContent = `Báo cáo: ${rep.channel_name || channelKey}`;
      bodyEl.innerHTML = `
        <div class="item-meta" style="margin-top:0;">
          <span class="badge badge-red-soft">${esc((rep.platform || "").toUpperCase())}</span>
          <span>${Number(rep.analyzed_videos_count || 0).toLocaleString()} video</span>
          ${rep.updated_at ? `<span>${esc(rep.updated_at)}</span>` : ""}
          ${rep.channel_url ? `<a href="${esc(rep.channel_url)}" target="_blank" style="color:var(--red);font-weight:700;">Mở kênh</a>` : ""}
        </div>
        <div class="report-kpi-grid">
          <div class="report-kpi"><div class="report-kpi-val">${Number(m.total_videos || 0).toLocaleString()}</div><div class="report-kpi-lbl">Tổng video quét</div></div>
          <div class="report-kpi"><div class="report-kpi-val">${formatViews(m.avg_views || 0)}</div><div class="report-kpi-lbl">View trung bình</div></div>
          <div class="report-kpi"><div class="report-kpi-val">${formatViews(m.max_views || 0)}</div><div class="report-kpi-lbl">View cao nhất</div></div>
          <div class="report-kpi"><div class="report-kpi-val">${esc(String(m.viral_rate_pct || 0))}%</div><div class="report-kpi-lbl">Tỷ lệ Viral (${m.viral_count || 0})</div></div>
        </div>
        <div class="report-md">${renderMarkdownToHtml(rep.report_md || "")}</div>`;
      footEl.innerHTML = `
        <button class="btn btn-outline btn-sm" id="btn-rep-copy" type="button">${ICONS.copy} Copy</button>
        <button class="btn btn-primary btn-sm" id="btn-rep-send" type="button">${ICONS.send} Gửi .docx</button>
        <button class="btn btn-soft-red btn-sm" id="btn-rep-rerun" type="button">${ICONS.refresh} Phân tích lại</button>`;
      document.getElementById("btn-rep-copy").onclick = () => copyText(`${rep.channel_name}\n\n${rep.report_md || ""}`, "Đã copy báo cáo!");
      const sendB = document.getElementById("btn-rep-send");
      sendB.onclick = () => sendChannelReportDocx(channelKey, sendB);
      document.getElementById("btn-rep-rerun").onclick = () => {
        closeReaderModal();
        startChannelAnalyze(channelKey, {
          platform: rep.platform || "",
          totalScanned: Number(rep.analyzed_videos_count || 1),
          forceRescan: false,
        });
      };
    } catch (err) {
      bodyEl.innerHTML = `<div style="color:var(--red);">${esc(err.message)}</div>`;
    }
  }

  async function loadChannels() {
    const q = document.getElementById("history-search").value.trim();
    const plat = document.getElementById("history-platform").value;
    const list = document.getElementById("channels-list");
    try {
      const data = await api(`/api/channels?q=${encodeURIComponent(q)}&platform=${encodeURIComponent(plat)}`);
      state.channelsCache = data.channels || [];
      state.channelsCache.forEach((c) => {
        if (c.has_report) state.channelHasReport[c.channel_key] = true;
      });
      renderChannels();
      if (state.openChannelKey && !state.channelVideosCache[state.openChannelKey] && !state.channelLoading[state.openChannelKey]) {
        fetchChannelVideos(state.openChannelKey);
      }
    } catch (err) {
      list.innerHTML = `<div class="card">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  function buildChannelVideosInnerHtml(key) {
    const payload = state.channelVideosCache[key];
    const chMeta = state.channelsCache.find((x) => x.channel_key === key) || {};
    const allVids = payload ? (payload.videos || []) : [];
    const totalAll = payload ? (payload.total_all || allVids.length) : 0;
    const totalTrans = payload ? (payload.total_translated || 0) : 0;
    const totalScannedActual = payload ? Number(payload.total_scanned || 0) : 0;
    const sortMode = state.channelSort[key] || "time";
    const filterMode = state.channelFilter[key] || "all";
    const limit = state.channelLimit[key] || 60;
    const q = (state.channelQuery[key] || "").trim().toLowerCase();

    const legacyNotice = (totalScannedActual === 0 && Number(chMeta.total_videos_scanned || 0) > 0)
      ? `<div class="ch-analyze-progress" style="background:#FFFBEB;border-color:#FDE68A;color:#92400E;">Kênh này được quét trước bản lưu Kho Cloud (${chMeta.total_videos_scanned} video). Hãy bấm <b>Quét lại</b> ở trên để nạp đầy đủ danh sách video vào Kho!</div>`
      : "";

    let listVids = filterMode === "translated" ? allVids.filter((v) => v.is_translated) : allVids.slice();
    if (q) {
      listVids = listVids.filter(
        (v) => (v.title_vi || "").toLowerCase().includes(q) || (v.video_id || "").toLowerCase().includes(q)
      );
    }
    if (sortMode === "views") {
      listVids.sort((a, b) => (b.views - a.views) || (b.created - a.created) || (a.scan_order - b.scan_order));
    } else {
      listVids.sort((a, b) => {
        const ah = a.created > 0 ? 0 : 1;
        const bh = b.created > 0 ? 0 : 1;
        return (ah - bh) || (b.created - a.created) || (a.scan_order - b.scan_order);
      });
    }

    const visible = listVids.slice(0, limit);
    const remaining = listVids.length - visible.length;

    const controlsHtml = `
      <div class="ch-controls">
        <div class="ch-pill-group">
          <button class="kw-filter-btn ${filterMode === "all" ? "active" : ""}" type="button" data-ch-filter="${esc(key)}" data-fval="all">Toàn bộ (${totalAll})</button>
          <button class="kw-filter-btn ${filterMode === "translated" ? "active" : ""}" type="button" data-ch-filter="${esc(key)}" data-fval="translated">Đã dịch (${totalTrans})</button>
        </div>
        <div class="ch-pill-group">
          <button class="kw-filter-btn ${sortMode === "time" ? "active" : ""}" type="button" data-ch-sort="${esc(key)}" data-sval="time">Mới nhất</button>
          <button class="kw-filter-btn ${sortMode === "views" ? "active" : ""}" type="button" data-ch-sort="${esc(key)}" data-sval="views">Nhiều view</button>
        </div>
      </div>`;

    const emptyMsg = q
      ? "Không tìm thấy video phù hợp."
      : (filterMode === "translated"
        ? "Chưa có video nào dịch từ kênh này."
        : "Chưa có danh sách video. Hãy bấm Quét lại để đồng bộ lên Kho.");

    const vidRows = visible.map((v) => `
      <div class="kw-row ${v.is_translated ? "kw-custom" : ""}">
        <div class="kw-text">
          <div class="kw-zh" style="font-size:13.2px;">${esc(v.title_vi)}</div>
          <div class="ch-vid-meta">
            ${v.is_translated ? `<span class="kw-tag kw-tag-src">✓ Đã dịch</span>` : ""}
            ${v.scheduled_date ? `<button class="kho-slot-pill ${v.selected_for_slot ? "selected-slot" : ""}" type="button" data-ch-jump-cal="${esc(v.scheduled_date)}" style="padding:1px 6px;font-size:10px;">${v.selected_for_slot ? "✓ Chọn quay" : "Xây kênh"} · ${fmtShortVnDate(v.scheduled_date)}</button>` : ""}
            ${v.views > 0 ? `<span class="ch-meta-item">${ICONS.eye} ${formatViews(v.views)}</span>` : ""}
            ${v.comments > 0 ? `<span class="ch-meta-item">${ICONS.chat} ${formatViews(v.comments)}</span>` : ""}
            ${v.duration ? `<span class="ch-meta-item">${ICONS.clock} ${esc(v.duration)}</span>` : ""}
            ${v.date_str ? `<span class="ch-meta-item">${esc(v.date_str)}</span>` : ""}
            ${v.video_id ? `<code style="font-size:10.5px;">${esc(v.video_id)}</code>` : ""}
          </div>
        </div>
        <div class="kw-btns">
          ${v.is_translated ? `
            <button class="btn btn-primary btn-sm" type="button" data-ch-read="${esc(v.cache_key)}" style="padding:5px 8px;font-size:11.5px;">${ICONS.doc} Đọc</button>
            <button class="btn btn-soft-red btn-sm" type="button" data-ch-attach="${esc(v.cache_key)}" data-ch-title="${esc(v.title_vi)}" style="padding:5px 8px;font-size:11.5px;">${ICONS.plus} Lịch</button>
            <button class="btn btn-outline btn-sm" type="button" data-ch-resend="${esc(v.cache_key)}" style="padding:5px 8px;font-size:11.5px;">${ICONS.send} Tele</button>
          ` : `
            ${v.url ? `<button class="btn btn-primary btn-sm" type="button" data-ch-trans-url="${esc(v.url)}" style="padding:5px 8px;font-size:11.5px;">${ICONS.play} Dịch</button>` : ""}
            ${v.url ? `<a class="btn btn-outline btn-sm" href="${esc(v.url)}" target="_blank" style="padding:5px 8px;font-size:11.5px;">${ICONS.link} Mở</a>` : ""}
          `}
        </div>
      </div>`).join("") || `<div style="padding:12px;text-align:center;color:var(--hint);font-size:12.2px;">${emptyMsg}</div>`;

    const moreBtn = remaining > 0
      ? `<button class="btn btn-outline btn-sm ch-more-btn" type="button" data-ch-more="${esc(key)}">Xem thêm (${remaining} video còn lại)</button>`
      : "";

    return `${legacyNotice}${controlsHtml}<div class="kw-table">${vidRows}</div>${moreBtn}`;
  }

  function bindChannelVideosEvents(rootEl) {
    rootEl.querySelectorAll("[data-ch-filter]").forEach((b) => {
      b.addEventListener("click", () => {
        haptic("light");
        const k = b.dataset.chFilter;
        state.channelFilter[k] = b.dataset.fval;
        state.channelLimit[k] = 60;
        refreshOpenChannelVideos(k);
      });
    });
    rootEl.querySelectorAll("[data-ch-sort]").forEach((b) => {
      b.addEventListener("click", () => {
        haptic("light");
        const k = b.dataset.chSort;
        state.channelSort[k] = b.dataset.sval;
        state.channelLimit[k] = 60;
        refreshOpenChannelVideos(k);
      });
    });
    rootEl.querySelectorAll("[data-ch-more]").forEach((b) => {
      b.addEventListener("click", () => {
        const k = b.dataset.chMore;
        state.channelLimit[k] = (state.channelLimit[k] || 60) + 60;
        refreshOpenChannelVideos(k);
      });
    });
    rootEl.querySelectorAll("[data-ch-read]").forEach((b) => {
      b.addEventListener("click", () => openSavedArticleReader(b.dataset.chRead));
    });
    rootEl.querySelectorAll("[data-ch-attach]").forEach((b) => {
      b.addEventListener("click", () => openAttachModal(b.dataset.chAttach, b.dataset.chTitle));
    });
    rootEl.querySelectorAll("[data-ch-jump-cal]").forEach((b) => {
      b.addEventListener("click", () => jumpToCalendarDate(b.dataset.chJumpCal));
    });
    rootEl.querySelectorAll("[data-ch-resend]").forEach((b) => {
      b.addEventListener("click", () => resendToTelegram(b.dataset.chResend, b));
    });
    rootEl.querySelectorAll("[data-ch-trans-url]").forEach((b) => {
      b.addEventListener("click", () => {
        switchTab("translate");
        startTranslate(b.dataset.chTransUrl, false);
      });
    });
  }

  function refreshOpenChannelVideos(key) {
    const box = document.getElementById("ch-vids-container");
    if (!box || state.openChannelKey !== key) {
      renderChannels();
      return;
    }
    box.innerHTML = buildChannelVideosInnerHtml(key);
    bindChannelVideosEvents(box);
  }

  function renderChannels() {
    const list = document.getElementById("channels-list");
    const allCh = state.channelsCache || [];
    const scannedCount = allCh.filter((c) => Boolean(c.has_scanned_list)).length;
    const reportedCount = allCh.filter((c) => Boolean(c.has_report || state.channelHasReport[c.channel_key])).length;

    const btnAll = document.querySelector('#channels-filter-bar [data-ch-tab-filter="all"]');
    const btnSc = document.querySelector('#channels-filter-bar [data-ch-tab-filter="scanned"]');
    const btnRep = document.querySelector('#channels-filter-bar [data-ch-tab-filter="reported"]');
    if (btnAll) btnAll.textContent = `Tất cả (${allCh.length})`;
    if (btnSc) btnSc.textContent = `Đã quét kênh (${scannedCount})`;
    if (btnRep) btnRep.textContent = `Có báo cáo (${reportedCount})`;

    const visibleChannels = allCh.filter((c) => {
      if (state.channelsTabFilter === "scanned") return Boolean(c.has_scanned_list);
      if (state.channelsTabFilter === "reported") return Boolean(c.has_report || state.channelHasReport[c.channel_key]);
      return true;
    });

    if (!visibleChannels.length) {
      list.innerHTML = `<div class="card">${state.channelsTabFilter === "scanned" ? "Chưa có kênh nào được lưu danh sách video. Hãy quét kênh từ tab Quét kênh hoặc bấm Quét lại." : (state.channelsTabFilter === "reported" ? "Chưa có kênh nào có Báo cáo phân tích." : "Chưa có kênh nào được lưu.")}</div>`;
      return;
    }

    list.innerHTML = visibleChannels.map((ch) => {
      const key = ch.channel_key;
      const isOpen = state.openChannelKey === key;
      const canScan = ch.channel_url && ["bilibili", "douyin", "youtube", "tiktok", "facebook"].includes(ch.platform);
      const hasRep = Boolean(ch.has_report || state.channelHasReport[key]);
      const anJob = state.channelAnalyzeJobs[key];

      let bodyHtml = "";
      if (isOpen) {
        const actionBar = `
          <div class="item-actions" style="margin-bottom:9px;">
            ${hasRep ? `<button class="btn btn-primary btn-sm" type="button" data-ch-report="${esc(key)}">${ICONS.doc} Báo cáo</button>` : ""}
            ${(canScan || ch.total_videos_scanned > 0) ? `<button class="btn ${hasRep ? "btn-outline" : "btn-primary"} btn-sm" type="button" data-ch-analyze="${esc(key)}" data-ch-plat="${esc(ch.platform)}" data-ch-scanned="${Number(ch.total_videos_scanned || 0)}" ${anJob ? "disabled" : ""}>${anJob ? `<span class="spinner"></span> Đang phân tích` : `${ICONS.spark} Phân tích`}</button>` : ""}
            ${ch.channel_url ? `<button class="btn btn-outline btn-sm" type="button" data-ch-copy="${esc(ch.channel_url)}">${ICONS.copy} Copy</button>` : ""}
            ${ch.channel_url ? `<a class="btn btn-soft-red btn-sm" href="${esc(ch.channel_url)}" target="_blank">${ICONS.link} Mở</a>` : ""}
            ${canScan ? `<button class="btn btn-outline btn-sm" type="button" data-ch-scan-url="${esc(ch.channel_url)}" data-ch-scan-plat="${esc(ch.platform)}">${ICONS.refresh} Quét lại</button>` : ""}
          </div>
          ${anJob ? `<div class="ch-analyze-progress"><span class="spinner"></span><span>${esc(anJob.progress || "Đang phân tích kênh bằng Gemini...")}</span></div>` : ""}`;

        let contentHtml = "";
        if (state.channelLoading[key]) {
          contentHtml = `
            <div style="display:flex;align-items:center;gap:8px;padding:12px 4px;">
              <span class="spinner"></span>
              <span class="card-sub">Đang tải danh sách video...</span>
            </div>`;
        } else if (state.channelError[key]) {
          contentHtml = `
            <div style="padding:8px 4px;color:var(--red);font-size:12.5px;">
              ${esc(state.channelError[key])}
              <button class="btn btn-outline btn-sm" type="button" data-ch-reload="${esc(key)}" style="margin-left:8px;">Thử lại</button>
            </div>`;
        } else {
          const payload = state.channelVideosCache[key];
          const totalAll = payload ? (payload.total_all || 0) : 0;
          const curQ = state.channelQuery[key] || "";
          const searchBox = totalAll > 8
            ? `<input class="ch-search-input" type="text" placeholder="Tìm nhanh trong ${totalAll} video của kênh..." value="${esc(curQ)}" data-ch-search="${esc(key)}" />`
            : "";
          contentHtml = `${searchBox}<div id="ch-vids-container">${buildChannelVideosInnerHtml(key)}</div>`;
        }

        bodyHtml = `<div class="topic-body">${actionBar}${contentHtml}</div>`;
      }

      return `
        <div class="topic-card ${isOpen ? "open" : ""}">
          <button class="topic-head" type="button" data-toggle-ch="${esc(key)}" data-toggle-ch-url="${esc(ch.channel_url || "")}">
            <div class="topic-head-left">
              <div class="topic-head-title">${esc(ch.channel_name)}</div>
              <div class="topic-head-badges">
                <span class="badge badge-red-soft">${esc(ch.platform.toUpperCase())}</span>
                ${hasRep ? `<span class="badge badge-ok">${ICONS.doc} Báo cáo</span>` : ""}
                ${ch.has_scanned_list ? `<span class="badge" style="background:#EEF4FF;color:#1D4ED8;">✓ ${ch.total_videos_scanned} video trong Kho</span>` : (ch.total_videos_scanned ? `<span class="badge badge-warn">Cần quét lại (${ch.total_videos_scanned})</span>` : "")}
                ${ch.downloaded_count ? `<span class="badge badge-ok">${ch.downloaded_count} đã dịch</span>` : (!ch.total_videos_scanned ? `<span class="badge badge-muted">0 video</span>` : "")}
              </div>
            </div>
            <span class="topic-chevron">${ICONS.chev}</span>
          </button>
          ${bodyHtml}
        </div>`;
    }).join("");

    // Tapping a channel header BOTH auto-copies channel URL AND toggles the full video list!
    list.querySelectorAll("[data-toggle-ch]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.toggleCh;
        const url = btn.dataset.toggleChUrl || "";
        if (url) {
          copyText(url, `Đã copy link kênh!`);
        } else {
          haptic("light");
        }
        const opening = state.openChannelKey !== key;
        state.openChannelKey = opening ? key : null;
        renderChannels();
        if (opening && !state.channelVideosCache[key] && !state.channelLoading[key]) {
          fetchChannelVideos(key);
        }
      });
    });

    list.querySelectorAll("[data-ch-search]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const k = inp.dataset.chSearch;
        state.channelQuery[k] = inp.value;
        state.channelLimit[k] = 60;
        refreshOpenChannelVideos(k);
      });
    });

    list.querySelectorAll("[data-ch-reload]").forEach((b) => {
      b.addEventListener("click", () => fetchChannelVideos(b.dataset.chReload, true));
    });

    list.querySelectorAll("[data-ch-copy]").forEach((b) => {
      b.addEventListener("click", () => copyText(b.dataset.chCopy, "Đã copy link kênh!"));
    });
    list.querySelectorAll("[data-ch-analyze]").forEach((b) => {
      b.addEventListener("click", () => startChannelAnalyze(b.dataset.chAnalyze, {
        platform: b.dataset.chPlat || "",
        totalScanned: Number(b.dataset.chScanned || 0),
        forceRescan: false,
      }));
    });
    list.querySelectorAll("[data-ch-report]").forEach((b) => {
      b.addEventListener("click", () => openChannelReportReader(b.dataset.chReport));
    });
    list.querySelectorAll("[data-ch-scan-url]").forEach((b) => {
      b.addEventListener("click", () => {
        const u = b.dataset.chScanUrl;
        const p = b.dataset.chScanPlat || "auto";
        switchTab("scan");
        document.getElementById("channel-input").value = u;
        state.scanPlatform = p;
        document.querySelectorAll("#scan-plat-pills .plat-pill").forEach((x) => x.classList.toggle("active", x.dataset.splat === p));
        document.getElementById("btn-scan").click();
      });
    });

    const box = document.getElementById("ch-vids-container");
    if (box) bindChannelVideosEvents(box);
  }

  async function loadHistory() {
    const q = document.getElementById("history-search").value.trim();
    const plat = document.getElementById("history-platform").value;
    const src = state.historySourceFilter || "";
    try {
      const data = await api(`/api/history?q=${encodeURIComponent(q)}&platform=${encodeURIComponent(plat)}&source=${encodeURIComponent(src)}`);
      const bAll = document.querySelector('#history-source-bar [data-hist-src=""]');
      const bXk = document.querySelector('#history-source-bar [data-hist-src="xay_kenh"]');
      const bSel = document.querySelector('#history-source-bar [data-hist-src="selected"]');
      if (bAll) bAll.textContent = `Tất cả (${data.total_all ?? data.total})`;
      if (bXk) bXk.textContent = `Từ Xây kênh (${data.xay_kenh_count ?? 0})`;
      if (bSel) bSel.textContent = `Đã chọn quay (${data.selected_count ?? 0})`;

      const list = document.getElementById("history-list");
      list.innerHTML = (data.items || []).map((it) => {
        let slotBadge = "";
        if (it.scheduled_date) {
          const dLabel = fmtShortVnDate(it.scheduled_date);
          const tc = it.topic_code ? ` · ${esc(it.topic_code)}` : "";
          slotBadge = `<button class="kho-slot-pill ${it.selected_for_slot ? "selected-slot" : ""}" type="button" data-jump-cal="${esc(it.scheduled_date)}">${it.selected_for_slot ? "✓ Chọn quay" : "Xây kênh"} · ${dLabel}${tc}</button>`;
        }
        return `
        <div class="item-card">
          <div class="item-top">
            <div class="item-title">${esc(it.title_vi)}</div>
            <span class="badge badge-red-soft">${esc(it.platform.toUpperCase())}</span>
          </div>
          <div class="item-meta">
            ${slotBadge}
            ${it.channel_name ? `<span style="font-weight:600;color:var(--text);">${esc(it.channel_name)}</span>` : ""}
            <code>${esc(it.video_id)}</code>
            <span>${esc(it.updated_at)}</span>
          </div>
          <div class="item-actions">
            <button class="btn btn-primary btn-sm" type="button" data-read-key="${esc(it.cache_key)}">${ICONS.doc} Đọc bài</button>
            <button class="btn btn-outline btn-sm" type="button" data-resend-key="${esc(it.cache_key)}">${ICONS.send} Gửi Telegram</button>
            <button class="btn btn-soft-red btn-sm" type="button" data-attach-key="${esc(it.cache_key)}" data-attach-title="${esc(it.title_vi)}">${ICONS.plus} Lịch</button>
            ${it.download_url ? `<a class="btn btn-outline btn-sm" href="${it.download_url}" target="_blank">${ICONS.download} .docx</a>` : ""}
          </div>
        </div>`;
      }).join("") || `<div class="card">Chưa có video nào.</div>`;
      list.querySelectorAll("[data-read-key]").forEach((b) => {
        b.addEventListener("click", () => openSavedArticleReader(b.dataset.readKey));
      });
      list.querySelectorAll("[data-resend-key]").forEach((b) => {
        b.addEventListener("click", () => resendToTelegram(b.dataset.resendKey, b));
      });
      list.querySelectorAll("[data-attach-key]").forEach((b) => {
        b.addEventListener("click", () => openAttachModal(b.dataset.attachKey, b.dataset.attachTitle));
      });
      list.querySelectorAll("[data-jump-cal]").forEach((b) => {
        b.addEventListener("click", () => jumpToCalendarDate(b.dataset.jumpCal));
      });
    } catch (err) {
      document.getElementById("history-list").innerHTML = `<div class="card">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  async function resendToTelegram(cacheKey, btnEl = null) {
    if (btnEl) btnEl.disabled = true;
    try {
      await api("/api/history/resend", { method: "POST", body: JSON.stringify({ cache_key: cacheKey }) });
      haptic("medium");
      toast("Đã gửi file .docx vào Telegram!");
    } catch (err) {
      toast(`Lỗi: ${err.message}`);
    } finally {
      if (btnEl) btnEl.disabled = false;
    }
  }

  let _libSearchTimer = null;
  document.getElementById("history-search").addEventListener("input", () => {
    clearTimeout(_libSearchTimer);
    _libSearchTimer = setTimeout(() => loadLibraryView(), 180);
  });
  document.getElementById("history-platform").addEventListener("change", () => loadLibraryView());

  loadStatus();
  loadTikTokPlan();
})();