/* ==========================================================================
   RGUKT RK Valley Smart Student Assistant - Frontend Logic (Vanilla JS)
   Zero API keys in frontend: all AI calls go securely through FastAPI (/api).
   ========================================================================== */

(() => {
  "use strict";

  const state = {
    currentSessionId: null,
    isSending: false,
    sessions: [],
    documents: [],
    faqs: [],
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  const elements = {
    sidebar: $("sidebar"),
    sidebarBackdrop: $("sidebarBackdrop"),
    openSidebarBtn: $("openSidebarBtn"),
    closeSidebarBtn: $("closeSidebarBtn"),
    newChatBtn: $("newChatBtn"),
    sessionList: $("sessionList"),
    pdfDropzone: $("pdfDropzone"),
    pdfFileInput: $("pdfFileInput"),
    pdfUploadStatus: $("pdfUploadStatus"),
    pdfCountBadge: $("pdfCountBadge"),
    documentList: $("documentList"),
    faqSearchInput: $("faqSearchInput"),
    openAddFaqBtn: $("openAddFaqBtn"),
    faqList: $("faqList"),
    currentChatTitle: $("currentChatTitle"),
    statusPill: $("statusPill"),
    statusText: $("statusText"),
    themeToggleBtn: $("themeToggleBtn"),
    themeIconSun: $("themeIconSun"),
    themeIconMoon: $("themeIconMoon"),
    messagesContainer: $("messagesContainer"),
    welcomeScreen: $("welcomeScreen"),
    messageList: $("messageList"),
    chatForm: $("chatForm"),
    messageInput: $("messageInput"),
    sendBtn: $("sendBtn"),
    chunkModal: $("chunkModal"),
    chunkModalTitle: $("chunkModalTitle"),
    chunkModalBody: $("chunkModalBody"),
    addFaqModal: $("addFaqModal"),
    addFaqForm: $("addFaqForm"),
    toastContainer: $("toastContainer"),
  };

  // --- Utilities ---

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  /**
   * Safe lightweight Markdown renderer.
   * All user/assistant text is HTML-escaped BEFORE applying formatting rules.
   */
  function renderSafeMarkdown(rawText) {
    const escaped = escapeHtml(rawText);
    const codeBlocks = [];

    // Pull out fenced code blocks first
    let text = escaped.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (_match, _lang, code) => {
      const token = `@@CODE_BLOCK_${codeBlocks.length}@@`;
      codeBlocks.push(`<pre><code>${code.trim()}</code></pre>`);
      return token;
    });

    // Inline formatting
    text = text
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

    // Convert safe https/http links only
    text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
      return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    });

    const lines = text.split("\n");
    const htmlParts = [];
    let inUl = false;
    let inOl = false;

    const closeLists = () => {
      if (inUl) {
        htmlParts.push("</ul>");
        inUl = false;
      }
      if (inOl) {
        htmlParts.push("</ol>");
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
        htmlParts.push(line);
        continue;
      }

      const ulMatch = line.match(/^[-*]\s+(.*)$/);
      if (ulMatch) {
        if (inOl) {
          htmlParts.push("</ol>");
          inOl = false;
        }
        if (!inUl) {
          htmlParts.push("<ul>");
          inUl = true;
        }
        htmlParts.push(`<li>${ulMatch[1]}</li>`);
        continue;
      }

      const olMatch = line.match(/^\d+\.\s+(.*)$/);
      if (olMatch) {
        if (inUl) {
          htmlParts.push("</ul>");
          inUl = false;
        }
        if (!inOl) {
          htmlParts.push("<ol>");
          inOl = true;
        }
        htmlParts.push(`<li>${olMatch[1]}</li>`);
        continue;
      }

      closeLists();
      htmlParts.push(`<p>${line}</p>`);
    }
    closeLists();

    let finalHtml = htmlParts.join("");
    codeBlocks.forEach((block, i) => {
      finalHtml = finalHtml.replace(`@@CODE_BLOCK_${i}@@`, block);
    });
    return finalHtml;
  }

  function formatTime(isoString) {
    if (!isoString) return "";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 KB";
    if (bytes < 1024 * 1024) {
      return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    }
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function showToast(message, type = "info") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    elements.toastContainer.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3600);
  }

  function scrollToBottom() {
    elements.messagesContainer.scrollTop = elements.messagesContainer.scrollHeight;
  }

  function openMobileSidebar() {
    elements.sidebar.classList.add("open");
    elements.sidebarBackdrop.classList.add("open");
  }

  function closeMobileSidebar() {
    elements.sidebar.classList.remove("open");
    elements.sidebarBackdrop.classList.remove("open");
  }

  function openModal(id) {
    $(id).classList.remove("hidden");
  }

  function closeModal(id) {
    $(id).classList.add("hidden");
  }

  // --- Theme ---

  function applyTheme(theme) {
    const dark = theme === "dark";
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    elements.themeIconSun.classList.toggle("hidden", dark);
    elements.themeIconMoon.classList.toggle("hidden", !dark);
    localStorage.setItem("rgukt_theme", dark ? "dark" : "light");
  }

  function initTheme() {
    const saved = localStorage.getItem("rgukt_theme");
    if (saved) {
      applyTheme(saved);
    } else if (window.matchMedia("(prefers-color-scheme: dark)").matches) {
      applyTheme("dark");
    }
  }

  // --- API Helper ---

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    let data = null;
    try {
      data = await resp.json();
    } catch (_err) {
      data = null;
    }
    if (!resp.ok) {
      const detail = (data && data.detail) || `Request failed (${resp.status})`;
      throw new Error(detail);
    }
    return data;
  }

  // --- Health Status ---

  async function refreshHealth() {
    try {
      const health = await apiFetch("/api/health");
      elements.statusPill.className = "status-pill";
      if (health.gemini_configured) {
        elements.statusPill.classList.add("status-ready");
        elements.statusText.textContent = "Gemini Ready";
        elements.statusPill.title = `Connected backend model: ${health.gemini_model}`;
      } else {
        elements.statusPill.classList.add("status-fallback");
        elements.statusText.textContent = "Retrieval Mode";
        elements.statusPill.title = "Add GEMINI_API_KEY in .env to enable Gemini AI answers.";
      }
      elements.pdfCountBadge.textContent = String(health.document_count ?? 0);
    } catch (_err) {
      elements.statusPill.className = "status-pill status-error";
      elements.statusText.textContent = "Offline";
    }
  }

  // --- Sessions (Chat History) ---

  async function loadSessions() {
    try {
      state.sessions = await apiFetch("/api/sessions");
      renderSessions();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderSessions() {
    const container = elements.sessionList;
    if (!state.sessions.length) {
      container.innerHTML = `<div class="empty-hint">No saved chats yet. Start a conversation!</div>`;
      return;
    }

    container.innerHTML = "";
    state.sessions.forEach((session) => {
      const item = document.createElement("div");
      item.className = `session-item${session.id === state.currentSessionId ? " active" : ""}`;
      item.setAttribute("role", "button");
      item.tabIndex = 0;

      const info = document.createElement("div");
      info.className = "session-info";
      info.innerHTML = `
        <div class="session-title">${escapeHtml(session.title)}</div>
        <div class="session-meta">${session.message_count} message${session.message_count === 1 ? "" : "s"}</div>
      `;

      const delBtn = document.createElement("button");
      delBtn.className = "item-delete-btn";
      delBtn.type = "button";
      delBtn.title = "Delete chat";
      delBtn.setAttribute("aria-label", `Delete chat ${session.title}`);
      delBtn.innerHTML = `
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      `;

      delBtn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await deleteSession(session.id);
      });

      const selectHandler = () => selectSession(session.id);
      item.addEventListener("click", selectHandler);
      item.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectHandler();
        }
      });

      item.appendChild(info);
      item.appendChild(delBtn);
      container.appendChild(item);
    });
  }

  async function selectSession(sessionId) {
    try {
      const detail = await apiFetch(`/api/sessions/${sessionId}`);
      state.currentSessionId = detail.id;
      elements.currentChatTitle.textContent = detail.title;
      elements.messageList.innerHTML = "";

      if (detail.messages.length > 0) {
        elements.welcomeScreen.classList.add("hidden");
        detail.messages.forEach((msg) => appendMessage(msg));
        scrollToBottom();
      } else {
        elements.welcomeScreen.classList.remove("hidden");
      }

      renderSessions();
      closeMobileSidebar();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function deleteSession(sessionId) {
    try {
      await apiFetch(`/api/sessions/${sessionId}`, { method: "DELETE" });
      if (state.currentSessionId === sessionId) {
        startNewChat();
      }
      await loadSessions();
      showToast("Chat deleted.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function startNewChat() {
    state.currentSessionId = null;
    elements.currentChatTitle.textContent = "New Chat";
    elements.messageList.innerHTML = "";
    elements.welcomeScreen.classList.remove("hidden");
    renderSessions();
    closeMobileSidebar();
    elements.messageInput.focus();
  }

  // --- Messages & Sources ---

  function appendMessage(msg) {
    const row = document.createElement("div");
    row.className = `message-row ${msg.role}`;

    const bubble = document.createElement("div");
    bubble.className = "message-bubble";
    if (msg.role === "assistant") {
      bubble.innerHTML = renderSafeMarkdown(msg.content);
    } else {
      bubble.innerHTML = renderSafeMarkdown(msg.content);
    }
    row.appendChild(bubble);

    // Source citations under assistant messages
    if (msg.role === "assistant" && Array.isArray(msg.sources) && msg.sources.length > 0) {
      const sourcesWrap = document.createElement("div");
      sourcesWrap.className = "sources-wrap";

      const label = document.createElement("div");
      label.className = "sources-label";
      label.textContent = `Sources (${msg.sources.length})`;
      sourcesWrap.appendChild(label);

      msg.sources.forEach((src) => {
        const card = document.createElement("div");
        card.className = "source-item";

        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "source-toggle";

        const sub = src.type === "pdf" && src.page_number
          ? `Page ${src.page_number}`
          : (src.subtitle || "");

        toggle.innerHTML = `
          <div class="source-left">
            <span class="source-badge ${escapeHtml(src.type)}">${escapeHtml(src.type)}</span>
            <span class="source-title-text">${escapeHtml(src.title)}</span>
          </div>
          <span class="source-sub-text">${escapeHtml(sub)}</span>
        `;

        const excerpt = document.createElement("div");
        excerpt.className = "source-excerpt";
        excerpt.textContent = src.excerpt || "";

        toggle.addEventListener("click", () => {
          card.classList.toggle("open");
        });

        card.appendChild(toggle);
        card.appendChild(excerpt);
        sourcesWrap.appendChild(card);
      });

      row.appendChild(sourcesWrap);
    }

    const meta = document.createElement("div");
    meta.className = "message-meta";
    const timeText = formatTime(msg.created_at);
    if (msg.role === "assistant") {
      const isFallback = msg.mode && msg.mode !== "gemini";
      const tagLabel = isFallback ? "Retrieval Mode" : "Gemini AI";
      meta.innerHTML = `
        <span class="mode-tag${isFallback ? " fallback" : ""}">${tagLabel}</span>
        <span>${escapeHtml(timeText)}</span>
      `;
    } else {
      meta.textContent = timeText;
    }
    row.appendChild(meta);

    elements.messageList.appendChild(row);
  }

  function appendTypingIndicator() {
    const row = document.createElement("div");
    row.className = "message-row assistant";
    row.id = "typingIndicatorRow";
    row.innerHTML = `
      <div class="message-bubble">
        <div class="typing-dots" aria-label="Assistant is thinking">
          <span></span><span></span><span></span>
        </div>
      </div>
    `;
    elements.messageList.appendChild(row);
    scrollToBottom();
  }

  function removeTypingIndicator() {
    const el = $("typingIndicatorRow");
    if (el) el.remove();
  }

  async function sendMessage(rawText) {
    const text = (rawText ?? elements.messageInput.value).trim();
    if (!text || state.isSending) return;

    state.isSending = true;
    elements.sendBtn.disabled = true;
    elements.messageInput.value = "";
    autoResizeTextarea();
    elements.welcomeScreen.classList.add("hidden");

    // Optimistic user bubble
    const tempUserRow = document.createElement("div");
    tempUserRow.className = "message-row user";
    tempUserRow.id = "tempUserRow";
    tempUserRow.innerHTML = `<div class="message-bubble">${renderSafeMarkdown(text)}</div>`;
    elements.messageList.appendChild(tempUserRow);
    appendTypingIndicator();

    try {
      const resp = await apiFetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          session_id: state.currentSessionId,
        }),
      });

      tempUserRow.remove();
      removeTypingIndicator();

      state.currentSessionId = resp.session_id;
      elements.currentChatTitle.textContent = resp.session_title;

      appendMessage(resp.user_message);
      appendMessage(resp.assistant_message);
      scrollToBottom();
      await loadSessions();
    } catch (err) {
      tempUserRow.remove();
      removeTypingIndicator();
      showToast(err.message || "Failed to send message.", "error");
      appendMessage({
        role: "assistant",
        content: `Sorry, something went wrong: ${err.message}`,
        sources: [],
        mode: "gemini_error_fallback",
        created_at: new Date().toISOString(),
      });
      scrollToBottom();
    } finally {
      state.isSending = false;
      elements.sendBtn.disabled = false;
      elements.messageInput.focus();
    }
  }

  function autoResizeTextarea() {
    const ta = elements.messageInput;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 150)}px`;
  }

  // --- PDF Documents ---

  async function loadDocuments() {
    try {
      state.documents = await apiFetch("/api/documents");
      elements.pdfCountBadge.textContent = String(state.documents.length);
      renderDocuments();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderDocuments() {
    const container = elements.documentList;
    if (!state.documents.length) {
      container.innerHTML = `<div class="empty-hint">No PDFs uploaded yet. Upload official circulars or syllabi to ground answers with exact page citations.</div>`;
      return;
    }

    container.innerHTML = "";
    state.documents.forEach((doc) => {
      const card = document.createElement("div");
      card.className = "doc-card";

      card.innerHTML = `
        <div class="doc-card-top">
          <div>
            <div class="doc-name">${escapeHtml(doc.original_filename)}</div>
            <div class="doc-meta">${doc.page_count} page${doc.page_count === 1 ? "" : "s"} · ${doc.chunk_count} chunks · ${formatBytes(doc.file_size_bytes)}</div>
          </div>
        </div>
        <div class="doc-actions">
          <button class="secondary-btn small-btn" type="button" data-preview-id="${doc.id}">Preview</button>
          <button class="secondary-btn small-btn" type="button" data-delete-doc-id="${doc.id}">Delete</button>
        </div>
      `;

      card.querySelector("[data-preview-id]").addEventListener("click", () => {
        previewDocument(doc);
      });
      card.querySelector("[data-delete-doc-id]").addEventListener("click", () => {
        deleteDocument(doc.id, doc.original_filename);
      });

      container.appendChild(card);
    });
  }

  async function uploadPdfFile(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      showToast("Please select a valid .pdf file.", "error");
      return;
    }

    elements.pdfUploadStatus.classList.remove("hidden");
    elements.pdfUploadStatus.textContent = `Extracting text from ${file.name}...`;

    const formData = new FormData();
    formData.append("file", file);

    try {
      const doc = await apiFetch("/api/documents/upload", {
        method: "POST",
        body: formData,
      });
      showToast(`Uploaded ${doc.original_filename} (${doc.page_count} pages).`, "success");
      await loadDocuments();
      await refreshHealth();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      elements.pdfUploadStatus.classList.add("hidden");
      elements.pdfFileInput.value = "";
    }
  }

  async function previewDocument(doc) {
    elements.chunkModalTitle.textContent = doc.original_filename;
    elements.chunkModalBody.innerHTML = `<div class="empty-hint">Loading extracted text...</div>`;
    openModal("chunkModal");

    try {
      const chunks = await apiFetch(`/api/documents/${doc.id}/chunks`);
      if (!chunks.length) {
        elements.chunkModalBody.innerHTML = `<div class="empty-hint">No extracted chunks found.</div>`;
        return;
      }
      elements.chunkModalBody.innerHTML = chunks
        .map(
          (chunk) => `
          <div class="chunk-preview">
            <div class="chunk-preview-head">Page ${chunk.page_number} · Chunk ${chunk.chunk_index + 1}</div>
            <div>${escapeHtml(chunk.content)}</div>
          </div>
        `
        )
        .join("");
    } catch (err) {
      elements.chunkModalBody.innerHTML = `<div class="empty-hint">${escapeHtml(err.message)}</div>`;
    }
  }

  async function deleteDocument(docId, filename) {
    try {
      await apiFetch(`/api/documents/${docId}`, { method: "DELETE" });
      showToast(`Deleted ${filename}.`, "success");
      await loadDocuments();
      await refreshHealth();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // --- FAQs ---

  async function loadFaqs(searchQuery = "") {
    try {
      const url = searchQuery
        ? `/api/faqs?q=${encodeURIComponent(searchQuery)}`
        : "/api/faqs";
      state.faqs = await apiFetch(url);
      renderFaqs();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderFaqs() {
    const container = elements.faqList;
    if (!state.faqs.length) {
      container.innerHTML = `<div class="empty-hint">No matching FAQs found.</div>`;
      return;
    }

    container.innerHTML = "";
    state.faqs.forEach((faq) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "faq-card";
      btn.innerHTML = `
        <div class="faq-cat">${escapeHtml(faq.category)}</div>
        <div class="faq-q">${escapeHtml(faq.question)}</div>
      `;
      btn.addEventListener("click", () => {
        closeMobileSidebar();
        sendMessage(faq.question);
      });
      container.appendChild(btn);
    });
  }

  // --- Event Listeners ---

  function bindEvents() {
    // Sidebar tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => {
          const isActive = b === btn;
          b.classList.toggle("active", isActive);
          b.setAttribute("aria-selected", String(isActive));
        });
        document.querySelectorAll(".tab-panel").forEach((panel) => {
          panel.classList.toggle("active", panel.id === `tab-${target}`);
        });
      });
    });

    // Mobile drawer
    elements.openSidebarBtn.addEventListener("click", openMobileSidebar);
    elements.closeSidebarBtn.addEventListener("click", closeMobileSidebar);
    elements.sidebarBackdrop.addEventListener("click", closeMobileSidebar);

    // New chat
    elements.newChatBtn.addEventListener("click", startNewChat);

    // Theme toggle
    elements.themeToggleBtn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(current === "dark" ? "light" : "dark");
    });

    // Starter prompt cards
    document.querySelectorAll(".starter-card").forEach((card) => {
      card.addEventListener("click", () => {
        sendMessage(card.dataset.prompt || "");
      });
    });

    // Chat form & keyboard shortcut
    elements.chatForm.addEventListener("submit", (e) => {
      e.preventDefault();
      sendMessage();
    });

    elements.messageInput.addEventListener("input", autoResizeTextarea);
    elements.messageInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });

    // PDF upload click & drag-drop
    elements.pdfDropzone.addEventListener("click", () => elements.pdfFileInput.click());
    elements.pdfDropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        elements.pdfFileInput.click();
      }
    });
    elements.pdfFileInput.addEventListener("change", () => {
      if (elements.pdfFileInput.files && elements.pdfFileInput.files[0]) {
        uploadPdfFile(elements.pdfFileInput.files[0]);
      }
    });
    ["dragenter", "dragover"].forEach((evt) => {
      elements.pdfDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        elements.pdfDropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      elements.pdfDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        elements.pdfDropzone.classList.remove("dragover");
      });
    });
    elements.pdfDropzone.addEventListener("drop", (e) => {
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) uploadPdfFile(file);
    });

    // FAQ search with tiny debounce
    let faqTimer = null;
    elements.faqSearchInput.addEventListener("input", () => {
      clearTimeout(faqTimer);
      faqTimer = setTimeout(() => {
        loadFaqs(elements.faqSearchInput.value.trim());
      }, 200);
    });

    // Add FAQ modal
    elements.openAddFaqBtn.addEventListener("click", () => openModal("addFaqModal"));
    elements.addFaqForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/faqs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            category: $("faqCategory").value.trim(),
            question: $("faqQuestion").value.trim(),
            answer: $("faqAnswer").value.trim(),
            keywords: $("faqKeywords").value.trim(),
            source_label: $("faqSourceLabel").value.trim() || "Verified Campus FAQ",
          }),
        });
        elements.addFaqForm.reset();
        $("faqSourceLabel").value = "Verified Campus FAQ";
        closeModal("addFaqModal");
        showToast("FAQ saved to SQLite.", "success");
        await loadFaqs(elements.faqSearchInput.value.trim());
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Modal close triggers
    document.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", () => closeModal(el.dataset.closeModal));
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeModal("chunkModal");
        closeModal("addFaqModal");
        closeMobileSidebar();
      }
    });
  }

  // --- Init ---

  async function init() {
    initTheme();
    bindEvents();
    await Promise.all([refreshHealth(), loadSessions(), loadDocuments(), loadFaqs()]);
  }

  init();
})();
