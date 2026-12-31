// Shared API & UI helpers for Virtual GD Lab (no framework)

async function apiFetch(url, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: {},
    ...options,
  };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, opts);
  let data = null;
  const contentType = resp.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`;
    if (data && typeof data === "object" && data.detail != null) {
      if (typeof data.detail === "string") {
        detail = data.detail;
      } else if (Array.isArray(data.detail)) {
        detail = data.detail
          .map((item) => {
            if (typeof item === "string") return item;
            const field = Array.isArray(item.loc)
              ? item.loc.filter((p) => p !== "body").join(".")
              : "";
            const msg = item.msg || JSON.stringify(item);
            return field ? `${field}: ${msg}` : msg;
          })
          .join(" • ");
      } else {
        detail = JSON.stringify(data.detail);
      }
    } else if (typeof data === "string" && data.trim()) {
      detail = data;
    }
    const err = new Error(detail);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str == null ? "" : String(str);
  return div.innerHTML;
}

function showBanner(el, message, type = "info") {
  if (!el) return;
  el.className = `alert alert-${type}`;
  el.textContent = message;
  el.classList.remove("hidden");
}

function hideBanner(el) {
  if (!el) return;
  el.classList.add("hidden");
}

function showToast(message, type = "info", durationMs = 3400) {
  let container = document.querySelector(".toast-container");
  if (!container) {
    container = document.createElement("div");
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s";
    setTimeout(() => el.remove(), 260);
  }, durationMs);
}

function formatSeconds(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const mm = Math.floor(s / 60);
  const ss = s % 60;
  return `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}

function getInitials(name) {
  return String(name || "?")
    .replace(/^Dr\.\s*/i, "")
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}

function scoreBarHtml(score) {
  const n = Math.max(0, Math.min(5, Number(score) || 0));
  const pct = (n / 5) * 100;
  const cls = n >= 4 ? "high" : n <= 2 ? "low" : "";
  return `
    <div class="score-bar-wrap">
      <div class="score-bar"><div class="score-bar-fill ${cls}" style="width:${pct}%"></div></div>
      <strong>${n}/5</strong>
    </div>
  `;
}

async function logout() {
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } finally {
    window.location.href = "/";
  }
}

function statusBadge(status) {
  const map = {
    scheduled: "badge-gray",
    active: "badge-indigo",
    ended: "badge-amber",
    none: "badge-gray",
    pending: "badge-blue",
    transcribing: "badge-blue",
    evaluating: "badge-indigo",
    completed: "badge-green",
    failed: "badge-red",
    draft: "badge-amber",
    published: "badge-green",
  };
  const cls = map[status] || "badge-gray";
  return `<span class="badge ${cls}">${escapeHtml(status)}</span>`;
}
