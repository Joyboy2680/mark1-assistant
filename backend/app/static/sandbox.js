/* Personal Assistant Mark 1 — Step 1 Web Sandbox Client Logic */

(function () {
  "use strict";

  const chatStream = document.getElementById("chat-stream");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const btnSendMsg = document.getElementById("btn-send-msg");
  const btnSendHelp = document.getElementById("btn-send-help");
  const btnReset = document.getElementById("btn-reset-sandbox");
  const btnRefresh = document.getElementById("btn-refresh-state");
  const clockReadout = document.getElementById("clock-readout");
  const engineReadout = document.getElementById("engine-readout");
  const toastBanner = document.getElementById("toast-banner");

  const countTasks = document.getElementById("count-tasks");
  const countLogs = document.getElementById("count-logs");
  const tasksTbody = document.getElementById("tasks-tbody");
  const logsTbody = document.getElementById("logs-tbody");
  const probeResultBox = document.getElementById("probe-result-box");

  let toastTimer = null;

  function showToast(message) {
    if (!message) return;
    toastBanner.textContent = message;
    toastBanner.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastBanner.hidden = true;
    }, 3200);
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  /**
   * Allow only the safe Telegram HTML subset (`<b>`, `<i>`, `<s>`, `<code>`) produced by our backend.
   */
  function sanitizeTelegramHtml(rawHtml) {
    const template = document.createElement("template");
    template.innerHTML = rawHtml || "";
    const allowedTags = new Set(["B", "STRONG", "I", "EM", "S", "CODE", "BR"]);

    function cleanNode(node) {
      const children = Array.from(node.childNodes);
      for (const child of children) {
        if (child.nodeType === Node.ELEMENT_NODE) {
          if (!allowedTags.has(child.tagName)) {
            const textNode = document.createTextNode(child.textContent || "");
            node.replaceChild(textNode, child);
          } else {
            while (child.attributes.length > 0) {
              child.removeAttribute(child.attributes[0].name);
            }
            cleanNode(child);
          }
        }
      }
    }

    cleanNode(template.content);
    const wrapper = document.createElement("div");
    wrapper.appendChild(template.content.cloneNode(true));
    return wrapper.innerHTML;
  }

  function renderMessages(messages) {
    if (!messages || messages.length === 0) {
      chatStream.innerHTML = `
        <div class="empty-chat-hint">
          <strong>พร้อมทดสอบ Step 1 แบบ End-to-End</strong><br />
          คลิกปุ่มตัวอย่างด้านล่าง หรือพิมพ์คำสั่งภาษาไทย เช่น
          <code>+ จ่ายค่าไฟ พรุ่งนี้ 10:00 !ด่วน</code> เพื่อเรียก
          <code>POST /webhook/telegram</code> จริงบน FastAPI ทันที
        </div>`;
      return;
    }

    chatStream.innerHTML = "";
    for (const msg of messages) {
      const row = document.createElement("div");
      row.className = `msg-row ${msg.role === "user" ? "user" : "bot"}`;

      const bubble = document.createElement("div");
      bubble.className = "msg-bubble";
      if (msg.role === "user") {
        bubble.textContent = msg.html;
      } else {
        bubble.innerHTML = sanitizeTelegramHtml(msg.html);
      }
      row.appendChild(bubble);

      if (msg.reply_markup && Array.isArray(msg.reply_markup.inline_keyboard)) {
        const kbContainer = document.createElement("div");
        kbContainer.className = "inline-kb";
        for (const kbRow of msg.reply_markup.inline_keyboard) {
          for (const btn of kbRow) {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "inline-kb-btn";
            b.textContent = btn.text;
            b.addEventListener("click", () => handleInlineButton(msg.message_id, btn.callback_data));
            kbContainer.appendChild(b);
          }
        }
        row.appendChild(kbContainer);
      }

      const meta = document.createElement("div");
      meta.className = "msg-meta";
      const editedLabel = msg.edited ? " • แก้ไขแล้ว" : "";
      const uidLabel = msg.update_id ? `update #${msg.update_id}` : `msg #${msg.message_id}`;
      meta.textContent = `${uidLabel}${editedLabel}`;
      row.appendChild(meta);

      chatStream.appendChild(row);
    }
    chatStream.scrollTop = chatStream.scrollHeight;
  }

  function renderTasks(tasks) {
    countTasks.textContent = String(tasks.length);
    if (tasks.length === 0) {
      tasksTbody.innerHTML = `
        <tr>
          <td colspan="6" class="empty-state-box">ยังไม่มีรายการงานในฐานข้อมูล — ลองกดชิปตัวอย่างด้านซ้ายเพื่อสร้างงานแรก</td>
        </tr>`;
      return;
    }

    tasksTbody.innerHTML = tasks
      .map((t) => {
        const statusClass =
          t.status === "done"
            ? "badge-done"
            : t.status === "canceled"
            ? "badge-canceled"
            : "badge-pending";
        const prioBadge =
          t.priority === "high"
            ? `<span class="badge badge-high">high (ด่วน)</span>`
            : `<span class="mono-cell">${escapeHtml(t.priority)}</span>`;
        return `
          <tr>
            <td class="mono-cell"><strong>#${t.id}</strong></td>
            <td>${escapeHtml(t.title)}</td>
            <td><span class="badge ${statusClass}">${escapeHtml(t.status)}</span></td>
            <td>${prioBadge}</td>
            <td>${escapeHtml(t.due_at_bangkok || "—")}</td>
            <td class="mono-cell">${escapeHtml(t.due_at_utc || "NULL")}</td>
          </tr>`;
      })
      .join("");
  }

  function renderLogs(logs) {
    countLogs.textContent = String(logs.length);
    if (logs.length === 0) {
      logsTbody.innerHTML = `
        <tr>
          <td colspan="6" class="empty-state-box">ยังไม่มีประวัติใน inbox_logs</td>
        </tr>`;
      return;
    }

    logsTbody.innerHTML = logs
      .map((log) => {
        const payloadHtml = log.parsed_payload
          ? `<pre class="payload-pre">${escapeHtml(JSON.stringify(log.parsed_payload, null, 2))}</pre>`
          : `<span class="mono-cell">—</span>`;
        const errHtml = log.error_message
          ? `<div style="color: var(--status-high-fg); font-size: 0.76rem;">${escapeHtml(log.error_message)}</div>`
          : "";
        return `
          <tr>
            <td class="mono-cell">#${log.id}</td>
            <td class="mono-cell">${escapeHtml(log.telegram_update_id ?? "—")}</td>
            <td><code>${escapeHtml(log.raw_text)}</code></td>
            <td>
              <div class="mono-cell"><strong>${escapeHtml(log.parsed_intent || "—")}</strong></div>
              <div class="mono-cell">${escapeHtml(log.validation_status)}</div>
              ${errHtml}
            </td>
            <td class="mono-cell">${log.latency_ms != null ? `${log.latency_ms} ms` : "—"}</td>
            <td>${payloadHtml}</td>
          </tr>`;
      })
      .join("");
  }

  async function refreshState() {
    const resp = await fetch("/api/sandbox/state");
    if (!resp.ok) return;
    const state = await resp.json();
    clockReadout.textContent = `Time: ${state.server_time_bangkok}`;
    engineReadout.textContent = `DB: ${state.db_engine}`;
    renderMessages(state.messages);
    renderTasks(state.tasks);
    renderLogs(state.inbox_logs);
  }

  async function sendTextMessage(text) {
    const trimmed = text.trim();
    if (!trimmed) return;
    btnSendMsg.disabled = true;
    try {
      const resp = await fetch("/api/sandbox/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: trimmed }),
      });
      const data = await resp.json();
      if (data.toast) showToast(data.toast);
      await refreshState();
    } finally {
      btnSendMsg.disabled = false;
    }
  }

  async function handleInlineButton(messageId, callbackData) {
    const resp = await fetch("/api/sandbox/callback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId, callback_data: callbackData }),
    });
    const data = await resp.json();
    if (data.toast) showToast(data.toast);
    await refreshState();
  }

  async function runProbe(probeType) {
    probeResultBox.textContent = "กำลังทดสอบ...";
    const resp = await fetch("/api/sandbox/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ probe_type: probeType }),
    });
    const data = await resp.json();
    probeResultBox.textContent = JSON.stringify(data, null, 2);
    await refreshState();
  }

  // Event bindings
  chatForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = chatInput.value;
    chatInput.value = "";
    await sendTextMessage(val);
    chatInput.focus();
  });

  btnSendHelp.addEventListener("click", () => sendTextMessage("/help"));

  document.querySelectorAll(".preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const cmd = chip.getAttribute("data-cmd");
      if (cmd) sendTextMessage(cmd);
    });
  });

  btnRefresh.addEventListener("click", refreshState);

  btnReset.addEventListener("click", async () => {
    await fetch("/api/sandbox/reset", { method: "POST" });
    probeResultBox.textContent = "ล้างข้อมูลเรียบร้อยแล้ว";
    showToast("ล้างข้อมูลทดสอบทั้งหมดแล้ว");
    await refreshState();
  });

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-tab");
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const isActive = b === btn;
        b.classList.toggle("active", isActive);
        b.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      document.getElementById("pane-tasks").hidden = target !== "tasks";
      document.getElementById("pane-logs").hidden = target !== "logs";
      document.getElementById("pane-probes").hidden = target !== "probes";
    });
  });

  document
    .getElementById("btn-probe-duplicate")
    .addEventListener("click", () => runProbe("duplicate_update"));
  document
    .getElementById("btn-probe-chat")
    .addEventListener("click", () => runProbe("unauthorized_chat"));
  document
    .getElementById("btn-probe-secret")
    .addEventListener("click", () => runProbe("invalid_secret"));

  // Initial load
  refreshState();
})();
