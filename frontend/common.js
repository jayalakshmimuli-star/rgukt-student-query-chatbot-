/* ==========================================================================
   RGUKT RK Valley Smart Student Assistant - Shared Frontend Helpers
   Zero API keys or admin credentials in frontend code.
   ========================================================================== */

window.RGUKT = (() => {
  "use strict";

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderSafeMarkdown(rawText) {
    const escaped = escapeHtml(rawText);
    const codeBlocks = [];

    let text = escaped.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (_m, _lang, code) => {
      const token = `@@CODE_BLOCK_${codeBlocks.length}@@`;
      codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
      return token;
    });

    text = text
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
      return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });

    const lines = text.split("\n");
    const parts = [];
    let inUl = false;
    let inOl = false;

    const closeLists = () => {
      if (inUl) {
        parts.push("</ul>");
        inUl = false;
      }
      if (inOl) {
        parts.push("</ol>");
        inOl = false;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        closeLists();
        continue;
      }
      if (line.startsWith("@@CODE_BLOCK_")) {
        closeLists();
        parts.push(line);
        continue;
      }
      const ul = line.match(/^[-*]\s+(.*)$/);
      if (ul) {
        if (inOl) {
          parts.push("</ol>");
          inOl = false;
        }
        if (!inUl) {
          parts.push("<ul>");
          inUl = true;
        }
        parts.push(`<li>${ul[1]}</li>`);
        continue;
      }
      const ol = line.match(/^\d+\.\s+(.*)$/);
      if (ol) {
        if (inUl) {
          parts.push("</ul>");
          inUl = false;
        }
        if (!inOl) {
          parts.push("<ol>");
          inOl = true;
        }
        parts.push(`<li>${ol[1]}</li>`);
        continue;
      }
      closeLists();
      parts.push(`<p>${line}</p>`);
    }
    closeLists();

    let html = parts.join("");
    codeBlocks.forEach((blk, idx) => {
      html = html.replace(`@@CODE_BLOCK_${idx}@@`, blk);
    });
    return html;
  }

  function showToast(message, type = "info") {
    let container = document.getElementById("toastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "toastContainer";
      container.className = "toast-container";
      document.body.appendChild(container);
    }
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, { credentials: "same-origin", ...options });
    let data = null;
    try {
      data = await resp.json();
    } catch (_err) {
      data = null;
    }
    if (!resp.ok) {
      const detail = (data && data.detail) || `Request failed (${resp.status})`;
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 KB";
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function formatDate(isoString) {
    if (!isoString) return "—";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });
  }

  function formatDateTime(isoString) {
    if (!isoString) return "—";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }

  function formatTime(isoString) {
    if (!isoString) return "";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  async function fetchCurrentUser() {
    try {
      return await apiFetch("/api/auth/me");
    } catch (_err) {
      return null;
    }
  }

  async function logoutAndRedirect(target = "/") {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch (_err) {
      // ignore network error during logout
    }
    window.location.href = target;
  }

  function setupPasswordToggles() {
    document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = document.getElementById(btn.dataset.togglePassword);
        if (!input) return;
        const hidden = input.type === "password";
        input.type = hidden ? "text" : "password";
        btn.textContent = hidden ? "Hide" : "Show";
      });
    });
  }

  function setupMobileDrawer() {
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    const openBtn = document.getElementById("openSidebarBtn");
    const closeBtn = document.getElementById("closeSidebarBtn");
    if (!sidebar || !backdrop) return;

    const close = () => {
      sidebar.classList.remove("open");
      backdrop.classList.remove("open");
    };
    const open = () => {
      sidebar.classList.add("open");
      backdrop.classList.add("open");
    };
    if (openBtn) openBtn.addEventListener("click", open);
    if (closeBtn) closeBtn.addEventListener("click", close);
    backdrop.addEventListener("click", close);
    return { open, close };
  }

  return {
    escapeHtml,
    renderSafeMarkdown,
    showToast,
    apiFetch,
    formatBytes,
    formatDate,
    formatDateTime,
    formatTime,
    fetchCurrentUser,
    logoutAndRedirect,
    setupPasswordToggles,
    setupMobileDrawer,
  };
})();
