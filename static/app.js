(() => {
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  if (tg) {
    tg.ready();
    tg.expand();
  }

  const initData = tg ? (tg.initData || "") : "";
  const state = {
    weekOffset: 0,
    scannedVideos: [],
    topicsLoaded: false,
  };

  function haptic(type = "light") {
    try { tg && tg.HapticFeedback && tg.HapticFeedback.impactOccurred(type); } catch (_) {}
  }

  function toast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function esc(str) {
    return String(str || "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
  }

  async function api(path, opts = {}) {
    const headers = Object.assign(
      { "Content-Type": "application/json", "X-Telegram-Init-Data": initData },
      opts.headers || {}
    );
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Lỗi HTTP ${res.status}`);
    return data;
  }

  // --- Navigation ---
  function switchTab(name) {
    haptic("light");
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    if (name === "tiktok") loadTikTokPlan();
    if (name === "library") { loadStatus(); loadHistory(); }
  }
  document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  // --- Tab 1: Translate Video ---
  document.getElementById("btn-paste").addEventListener("click", async () => {
    try {
      const txt = await navigator.clipboard.readText();
      if (txt) { document.getElementById("video-url").value = txt; toast("Đã dán link!"); }
    } catch (_) {
      toast("Hãy chạm giữ vào ô nhập để dán link.");
    }
  });

  async function startTranslate(urlOverride = null, forceOverride = null) {
    const urlInput = document.getElementById("video-url");
    const url = (urlOverride !== null ? urlOverride : urlInput.value).trim();
    if (!url) { toast("Vui lòng dán link video trước."); return; }
    if (urlOverride !== null) urlInput.value = urlOverride;

    const force = forceOverride !== null ? forceOverride : document.getElementById("opt-force").checked;
    const sendTg = document.getElementById("opt-send-tg").checked;
    const box = document.getElementById("translate-status-box");
    const btn = document.getElementById("btn-translate");

    haptic("medium");
    btn.disabled = true;
    box.classList.remove("hidden");
    box.innerHTML = `<div style="display:flex;align-items:center;gap:8px;"><span class="spinner"></span><b>Đang kiểm tra lọc trùng &amp; khởi chạy...</b></div>`;

    try {
      const resp = await api("/api/translate", {
        method: "POST",
        body: JSON.stringify({ url, force, send_to_telegram: sendTg }),
      });

      if (resp.status === "duplicate") {
        box.innerHTML = `
          <div class="item-top">
            <span class="badge badge-warn">⏭️ ĐÃ TẢI TRƯỚC ĐÓ — BỎ QUA</span>
            <span class="badge badge-muted">${esc(resp.platform.toUpperCase())}</span>
          </div>
          <div class="item-title" style="margin:6px 0;">${esc(resp.title_vi)}</div>
          <div class="item-meta">Mã: ${esc(resp.video_id)} · Đã xử lý lúc: ${esc(resp.processed_at)}</div>
          <div class="item-actions">
            ${resp.download_url ? `<a class="btn btn-success btn-sm" href="${resp.download_url}" target="_blank">📥 Tải file cũ</a>` : ""}
            <button class="btn btn-secondary btn-sm" id="btn-dup-resend">📤 Gửi lại vào Telegram</button>
            <button class="btn btn-primary btn-sm" id="btn-dup-force">🔄 Dịch lại từ đầu</button>
          </div>`;
        const btnResend = document.getElementById("btn-dup-resend");
        if (btnResend) btnResend.onclick = () => resendToTelegram(resp.cache_key);
        document.getElementById("btn-dup-force").onclick = () => startTranslate(url, true);
        btn.disabled = false;
        return;
      }

      pollJob(resp.job_id, (job) => {
        if (job.status === "running") {
          box.innerHTML = `<div style="display:flex;align-items:center;gap:8px;"><span class="spinner"></span><div><b>Đang xử lý...</b><div class="card-sub" style="margin:2px 0 0;">${esc(job.progress)}</div></div></div>`;
        } else if (job.status === "done") {
          const r = job.result || {};
          box.innerHTML = `
            <div class="item-top">
              <span class="badge badge-ok">✅ HOÀN TẤT</span>
              <span class="badge badge-info">${esc((r.platform || "").toUpperCase())}</span>
            </div>
            <div class="item-title" style="margin:6px 0;">${esc(r.title_vi)}</div>
            <div class="item-meta">${r.sent_to_telegram ? "Đã gửi file .docx thẳng vào chat Telegram!" : "File .docx báo chí 3 cột 11pt đã sẵn sàng."}</div>
            <div class="item-actions">
              ${r.download_url ? `<a class="btn btn-success btn-sm" href="${r.download_url}" target="_blank">📥 Tải file .docx</a>` : ""}
            </div>`;
          btn.disabled = false;
          haptic("medium");
        } else if (job.status === "error") {
          box.innerHTML = `<span class="badge badge-err">❌ LỖI</span><div class="item-meta" style="margin-top:6px;color:var(--danger);">${esc(job.error)}</div>`;
          btn.disabled = false;
        }
      });
    } catch (err) {
      box.innerHTML = `<span class="badge badge-err">❌ LỖI</span><div class="item-meta" style="margin-top:6px;color:var(--danger);">${esc(err.message)}</div>`;
      btn.disabled = false;
    }
  }
  document.getElementById("btn-translate").addEventListener("click", () => startTranslate());

  function pollJob(jobId, onUpdate) {
    const tick = async () => {
      try {
        const job = await api(`/api/jobs/${jobId}`);
        onUpdate(job);
        if (job.status === "running") setTimeout(tick, 1800);
      } catch (err) {
        onUpdate({ status: "error", error: err.message });
      }
    };
    tick();
  }

  // --- Tab 2: Bilibili Channel Scanner ---
  document.getElementById("btn-scan").addEventListener("click", async () => {
    const ch = document.getElementById("channel-input").value.trim();
    const maxV = parseInt(document.getElementById("scan-limit").value || "0", 10) || 0;
    if (!ch) { toast("Vui lòng nhập link kênh Bilibili hoặc UID."); return; }

    const box = document.getElementById("scan-status-box");
    const resBox = document.getElementById("scan-results-box");
    const btn = document.getElementById("btn-scan");
    haptic("medium");
    btn.disabled = true;
    resBox.classList.add("hidden");
    box.classList.remove("hidden");
    box.innerHTML = `<div style="display:flex;align-items:center;gap:8px;"><span class="spinner"></span><b>Đang quét kênh Bilibili...</b></div>`;

    try {
      const resp = await api("/api/scan", {
        method: "POST",
        body: JSON.stringify({ channel: ch, max_videos: maxV, send_to_telegram: true }),
      });
      pollJob(resp.job_id, (job) => {
        if (job.status === "running") {
          box.innerHTML = `<div style="display:flex;align-items:center;gap:8px;"><span class="spinner"></span><div><b>Đang quét...</b><div class="card-sub" style="margin:2px 0 0;">${esc(job.progress)}</div></div></div>`;
        } else if (job.status === "done") {
          const r = job.result || {};
          box.classList.add("hidden");
          resBox.classList.remove("hidden");
          document.getElementById("scan-channel-title").textContent = `${r.channel_name_vi} (UID ${r.mid})`;
          document.getElementById("scan-channel-meta").textContent = `${r.total_videos} video${r.sent_to_telegram ? " · Đã gửi Excel về Telegram" : ""}`;
          document.getElementById("scan-xlsx-link").href = r.download_url;
          state.scannedVideos = r.videos || [];
          renderScanList("");
          btn.disabled = false;
        } else if (job.status === "error") {
          box.innerHTML = `<span class="badge badge-err">❌ LỖI</span><div class="item-meta" style="margin-top:6px;color:var(--danger);">${esc(job.error)}</div>`;
          btn.disabled = false;
        }
      });
    } catch (err) {
      box.innerHTML = `<span class="badge badge-err">❌ LỖI</span><div class="item-meta" style="margin-top:6px;color:var(--danger);">${esc(err.message)}</div>`;
      btn.disabled = false;
    }
  });

  document.getElementById("scan-filter").addEventListener("input", (e) => renderScanList(e.target.value));

  function renderScanList(query) {
    const q = (query || "").trim().toLowerCase();
    const list = document.getElementById("scan-video-list");
    const filtered = state.scannedVideos.filter((v) => !q || (v.title_vi || "").toLowerCase().includes(q) || (v.bvid || "").toLowerCase().includes(q));
    list.innerHTML = filtered.slice(0, 80).map((v) => `
      <div class="item-card">
        <div class="item-title">${esc(v.title_vi)}</div>
        <div class="item-meta">👁️ ${Number(v.views || 0).toLocaleString()} · 💬 ${Number(v.comments || 0).toLocaleString()} · ⏱️ ${esc(v.duration)} · <code>${esc(v.bvid)}</code></div>
        <div class="item-actions">
          <button class="btn btn-primary btn-sm" data-trans-url="${esc(v.url)}">🎬 Dịch video này</button>
          <a class="btn btn-secondary btn-sm" href="${esc(v.url)}" target="_blank">🔗 Mở Bilibili</a>
        </div>
      </div>`).join("") || `<div class="card">Không có video khớp từ khóa.</div>`;

    list.querySelectorAll("[data-trans-url]").forEach((b) => {
      b.addEventListener("click", () => {
        switchTab("translate");
        startTranslate(b.dataset.transUrl, false);
      });
    });
  }

  // --- Tab 3: TikTok Assistant Planner ---
  const STATUS_CYCLE = ["planned", "scripted", "filmed", "published"];
  const STATUS_LABEL = { planned: "📝 Kế hoạch", scripted: "✍️ Đã có kịch bản", filmed: "🎥 Đã quay", published: "✅ Đã đăng", skipped: "⏭️ Bỏ qua" };
  const DAY_VI = { 1: "Thứ 2", 2: "Thứ 3", 3: "Thứ 4", 4: "Thứ 5", 5: "Thứ 6", 6: "Thứ 7", 7: "Chủ nhật" };

  async function loadTikTokPlan() {
    try {
      const data = await api(`/api/tiktok/plan?week_offset=${state.weekOffset}`);
      document.getElementById("plan-title").textContent = `📅 Tuần #${data.week_number} (${data.total_slots} video)`;
      document.getElementById("plan-range").textContent = `${data.week_start} → ${data.week_end}`;
      document.querySelectorAll("#pace-pills .pill").forEach((p) => p.classList.toggle("active", Number(p.dataset.pace) === data.pace));

      const wrap = document.getElementById("tiktok-slots-list");
      wrap.innerHTML = data.slots.map((s) => {
        const isToday = s.date === data.today;
        const badgeCls = s.status === "published" ? "badge-ok" : (s.status === "filmed" || s.status === "scripted" ? "badge-info" : "badge-muted");
        return `
          <div class="item-card" style="${isToday ? "border-color:var(--accent);" : ""}">
            <div class="item-top">
              <div><span class="badge badge-info">${DAY_VI[s.weekday] || ""} · ${esc(s.date)}</span> ${isToday ? '<span class="badge badge-ok">HÔM NAY</span>' : ""}</div>
              <span class="badge ${badgeCls}">${STATUS_LABEL[s.status] || s.status}</span>
            </div>
            <div class="item-title">[${esc(s.topic_code)}] ${esc(s.topic_name)}</div>
            <div class="item-meta">Giai đoạn: ${esc(s.stage)} · Từ khóa săn: <b>${esc(s.keyword_zh || "—")}</b> ${s.keyword_vi ? `(${esc(s.keyword_vi)})` : ""}</div>
            <div class="item-actions">
              <button class="btn btn-secondary btn-sm" data-cycle-id="${s.id}" data-cur="${esc(s.status)}">🔄 Đổi trạng thái</button>
              ${s.keyword_zh ? `<button class="btn btn-secondary btn-sm" data-copy="${esc(s.keyword_zh)}">📋 Copy từ khóa Trung</button>` : ""}
            </div>
          </div>`;
      }).join("");

      wrap.querySelectorAll("[data-cycle-id]").forEach((b) => {
        b.addEventListener("click", async () => {
          const curIdx = STATUS_CYCLE.indexOf(b.dataset.cur);
          const nextSt = STATUS_CYCLE[(curIdx + 1) % STATUS_CYCLE.length];
          await api(`/api/tiktok/slot/${b.dataset.cycleId}/status`, { method: "POST", body: JSON.stringify({ status: nextSt }) });
          haptic("light");
          toast(`Đã chuyển sang: ${STATUS_LABEL[nextSt]}`);
          loadTikTokPlan();
        });
      });
      wrap.querySelectorAll("[data-copy]").forEach((b) => {
        b.addEventListener("click", async () => {
          try { await navigator.clipboard.writeText(b.dataset.copy); toast(`Đã copy: ${b.dataset.copy}`); } catch (_) { toast(b.dataset.copy); }
        });
      });
    } catch (err) {
      document.getElementById("tiktok-slots-list").innerHTML = `<div class="card">Lỗi tải lịch: ${esc(err.message)}</div>`;
    }
  }

  document.getElementById("btn-week-prev").addEventListener("click", () => { state.weekOffset--; loadTikTokPlan(); });
  document.getElementById("btn-week-now").addEventListener("click", () => { state.weekOffset = 0; loadTikTokPlan(); });
  document.getElementById("btn-week-next").addEventListener("click", () => { state.weekOffset++; loadTikTokPlan(); });

  document.querySelectorAll("#pace-pills .pill").forEach((p) => {
    p.addEventListener("click", async () => {
      const pace = Number(p.dataset.pace);
      await api("/api/tiktok/pace", { method: "POST", body: JSON.stringify({ videos_per_day: pace, rebuild_next_week: true }) });
      toast(`Đã đổi nhịp độ thành ${pace} video/ngày (áp dụng tuần tới)!`);
      loadTikTokPlan();
    });
  });

  document.querySelectorAll(".subtab").forEach((b) => {
    b.addEventListener("click", async () => {
      document.querySelectorAll(".subtab").forEach((x) => x.classList.toggle("active", x === b));
      const isSlots = b.dataset.subtab === "slots";
      document.getElementById("tiktok-slots-list").classList.toggle("hidden", !isSlots);
      document.getElementById("tiktok-topics-list").classList.toggle("hidden", isSlots);
      if (!isSlots && !state.topicsLoaded) {
        const data = await api("/api/tiktok/topics");
        state.topicsLoaded = true;
        document.getElementById("tiktok-topics-list").innerHTML = data.topics.map((t) => `
          <div class="item-card">
            <div class="item-top">
              <div class="item-title">[${esc(t.code)}] ${esc(t.name_vi)}</div>
              <span class="badge badge-info">${esc(t.stage)}</span>
            </div>
            <div class="item-meta">${esc(t.priority_group)} · ${esc(t.description_vi)}</div>
            <div class="pill-wrap">${(t.keywords_zh || []).slice(0, 6).map((kw) => `<span class="badge badge-muted">${esc(kw)}</span>`).join("")}</div>
          </div>`).join("");
      }
    });
  });

  // --- Tab 4: Library & System ---
  async function loadStatus() {
    try {
      const s = await api("/api/status");
      document.getElementById("header-status").innerHTML = `<span class="badge badge-ok">${s.dedup_total} video đã lưu</span>`;
      document.getElementById("system-pills").innerHTML = `
        <span class="badge ${s.gemini_ready ? "badge-ok" : "badge-err"}">${s.gemini_ready ? "✅" : "❌"} Gemini API</span>
        <span class="badge ${s.groq_ready ? "badge-ok" : "badge-warn"}">${s.groq_ready ? "✅" : "⚪"} Groq Whisper</span>
        <span class="badge ${s.bilibili_cookies_ready ? "badge-ok" : "badge-warn"}">${s.bilibili_cookies_ready ? "✅" : "⚪"} Cookie Bilibili</span>
        <span class="badge ${s.youtube_cookies_ready ? "badge-ok" : "badge-muted"}">${s.youtube_cookies_ready ? "✅" : "⚪"} Cookie YouTube</span>`;
      const plats = ["bilibili", "douyin", "youtube", "tiktok", "facebook"];
      document.getElementById("platform-stats").innerHTML = plats.map((p) => `
        <div class="stat-tile">
          <div class="stat-num">${(s.dedup_by_platform || {})[p] || 0}</div>
          <div class="stat-lbl">${p}</div>
        </div>`).join("") + `<div class="stat-tile"><div class="stat-num">${s.dedup_total}</div><div class="stat-lbl">Tổng</div></div>`;
    } catch (_) {}
  }

  async function loadHistory() {
    const q = document.getElementById("history-search").value.trim();
    const plat = document.getElementById("history-platform").value;
    try {
      const data = await api(`/api/history?q=${encodeURIComponent(q)}&platform=${encodeURIComponent(plat)}`);
      const list = document.getElementById("history-list");
      list.innerHTML = data.items.map((it) => `
        <div class="item-card">
          <div class="item-top">
            <div class="item-title">${esc(it.title_vi)}</div>
            <span class="badge badge-muted">${esc(it.platform.toUpperCase())}</span>
          </div>
          <div class="item-meta">Mã: <code>${esc(it.video_id)}</code> · ${esc(it.updated_at)}</div>
          <div class="item-actions">
            ${it.download_url ? `<a class="btn btn-success btn-sm" href="${it.download_url}" target="_blank">📥 Tải .docx</a>` : ""}
            ${it.has_file ? `<button class="btn btn-secondary btn-sm" data-resend-key="${esc(it.cache_key)}">📤 Gửi vào Telegram</button>` : ""}
          </div>
        </div>`).join("") || `<div class="card">Chưa có video nào trong kho lọc trùng.</div>`;
      list.querySelectorAll("[data-resend-key]").forEach((b) => {
        b.addEventListener("click", () => resendToTelegram(b.dataset.resendKey));
      });
    } catch (err) {
      document.getElementById("history-list").innerHTML = `<div class="card">Lỗi: ${esc(err.message)}</div>`;
    }
  }

  async function resendToTelegram(cacheKey) {
    try {
      await api("/api/history/resend", { method: "POST", body: JSON.stringify({ cache_key: cacheKey }) });
      haptic("medium");
      toast("✅ Đã gửi lại file .docx vào chat Telegram!");
    } catch (err) {
      toast(`❌ ${err.message}`);
    }
  }

  document.getElementById("history-search").addEventListener("input", () => loadHistory());
  document.getElementById("history-platform").addEventListener("change", () => loadHistory());

  // Initial load
  loadStatus();
})();
