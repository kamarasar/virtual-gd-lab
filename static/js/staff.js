document.addEventListener("DOMContentLoaded", async () => {
  const alertEl = document.getElementById("staff-alert");
  const userLabel = document.getElementById("user-label");
  const userAvatar = document.getElementById("user-avatar");
  const studentCheckboxes = document.getElementById("student-checkboxes");
  const createForm = document.getElementById("create-session-form");
  const sessionsEl = document.getElementById("sessions-container");
  const sampleBtn = document.getElementById("sample-data-btn");
  const reviewCard = document.getElementById("review-card");
  const reviewTitle = document.getElementById("review-title");
  const reviewStatus = document.getElementById("review-status");
  const transcriptBox = document.getElementById("transcript-box");
  const evalsContainer = document.getElementById("evaluations-container");
  const publishBtn = document.getElementById("publish-btn");
  const exportCsvBtn = document.getElementById("export-csv-btn");
  const exportJsonBtn = document.getElementById("export-json-btn");

  // Settings modal elements
  const settingsModal = document.getElementById("settings-modal");
  const settingsAlert = document.getElementById("settings-alert");
  const settingsModelSel = document.getElementById("settings-model");
  const settingsKeyInput = document.getElementById("settings-api-key");
  const modalKeyStatus = document.getElementById("modal-key-status");

  let activeReviewSessionId = null;
  let pollTimer = null;

  document.getElementById("logout-btn").addEventListener("click", logout);
  document.getElementById("refresh-sessions-btn").addEventListener("click", loadSessions);
  document.getElementById("refresh-status-btn").addEventListener("click", loadSettings);
  document.getElementById("close-review-btn").addEventListener("click", () => {
    reviewCard.classList.add("hidden");
    activeReviewSessionId = null;
  });

  function openSettingsModal() {
    hideBanner(settingsAlert);
    settingsKeyInput.value = "";
    settingsModal.classList.remove("hidden");
    loadSettings();
  }

  document.getElementById("open-settings-btn").addEventListener("click", openSettingsModal);
  document.getElementById("open-settings-btn-2").addEventListener("click", openSettingsModal);
  document.getElementById("close-settings-btn").addEventListener("click", () => {
    settingsModal.classList.add("hidden");
  });
  settingsModal.addEventListener("click", (e) => {
    if (e.target === settingsModal) settingsModal.classList.add("hidden");
  });

  // Verify logged in as staff
  try {
    const me = await apiFetch("/api/auth/me");
    if (me.user.role !== "staff") {
      window.location.href = "/student";
      return;
    }
    userLabel.textContent = `${me.user.name} (${me.user.id})`;
    userAvatar.textContent = getInitials(me.user.name);
  } catch (err) {
    window.location.href = "/";
    return;
  }

  // Load Settings & Server Status
  async function loadSettings() {
    try {
      const s = await apiFetch("/api/admin/settings");
      const keyBadge = document.getElementById("status-gemini-key");
      const lkBadge = document.getElementById("status-livekit");
      const modelEl = document.getElementById("status-gemini-model");
      const headerDot = document.getElementById("header-ai-dot");
      const kpiModel = document.getElementById("kpi-model");
      const kpiAiState = document.getElementById("kpi-ai-state");

      if (s.gemini_key_configured) {
        keyBadge.className = "badge badge-green";
        keyBadge.textContent = `Configured (${s.gemini_key_hint})`;
        modalKeyStatus.className = "badge badge-green";
        modalKeyStatus.textContent = `Active (${s.gemini_key_hint})`;
        headerDot.className = "status-dot online";
        kpiAiState.textContent = `Key ready (${s.gemini_key_hint})`;
      } else {
        keyBadge.className = "badge badge-red";
        keyBadge.textContent = "Not Set";
        modalKeyStatus.className = "badge badge-red";
        modalKeyStatus.textContent = "Missing Key";
        headerDot.className = "status-dot offline";
        kpiAiState.textContent = "Add key in AI Settings";
      }

      modelEl.textContent = s.gemini_model;
      kpiModel.textContent = s.gemini_model;

      if (s.livekit_online) {
        lkBadge.className = "badge badge-green";
        lkBadge.textContent = "Online";
      } else {
        lkBadge.className = "badge badge-amber";
        lkBadge.textContent = "Offline";
      }

      settingsModelSel.innerHTML = (s.available_models || [s.gemini_model])
        .map((m) => `<option value="${escapeHtml(m)}" ${m === s.gemini_model ? "selected" : ""}>${escapeHtml(m)}</option>`)
        .join("");
    } catch (err) {
      showToast(`Could not load settings: ${err.message}`, "error");
    }
  }

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = { gemini_model: settingsModelSel.value };
    const newKey = settingsKeyInput.value.trim();
    if (newKey) payload.gemini_api_key = newKey;
    try {
      await apiFetch("/api/admin/settings", { method: "PUT", body: payload });
      settingsKeyInput.value = "";
      showBanner(settingsAlert, "Settings saved to server .env and applied immediately.", "success");
      showToast("AI settings updated!", "success");
      await loadSettings();
    } catch (err) {
      showBanner(settingsAlert, err.message, "error");
    }
  });

  async function runGeminiTest(targetBanner) {
    try {
      showBanner(targetBanner, "Testing Gemini API connection...", "info");
      const res = await apiFetch("/api/admin/test-gemini", { method: "POST" });
      const msg = res.used_fallback
        ? `Connected! (${res.configured_model} busy, responded via ${res.responded_model})`
        : `Connected to ${res.responded_model} — ready to evaluate.`;
      showBanner(targetBanner, msg, "success");
      showToast(msg, "success");
    } catch (err) {
      showBanner(targetBanner, err.message, "error");
      showToast(err.message, "error");
    }
  }

  document.getElementById("modal-test-btn").addEventListener("click", () => runGeminiTest(settingsAlert));
  document.getElementById("quick-test-gemini-btn").addEventListener("click", () => runGeminiTest(alertEl));

  // Load students, settings, and sessions in parallel for faster initial render
  async function loadUsersForForm() {
    try {
      const users = await apiFetch("/api/users");
      const students = users.filter((u) => u.role === "student");
      studentCheckboxes.innerHTML = students
        .map(
          (u) => `
      <label class="checkbox-item">
        <input type="checkbox" name="student_ids" value="${escapeHtml(u.id)}" />
        <span><strong>${escapeHtml(u.id)}</strong> ${escapeHtml(u.name)}</span>
      </label>
    `
        )
        .join("");
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  createForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const topic = document.getElementById("topic-input").value.trim();
    const duration = Number(document.getElementById("duration-input").value);
    const checked = Array.from(document.querySelectorAll('input[name="student_ids"]:checked')).map(
      (el) => el.value
    );
    if (checked.length < 2 || checked.length > 6) {
      showBanner(alertEl, "Please select between 2 and 6 students.", "warning");
      return;
    }
    try {
      const created = await apiFetch("/api/sessions", {
        method: "POST",
        body: { topic, duration_minutes: duration, student_ids: checked },
      });
      createForm.reset();
      document.getElementById("duration-input").value = "10";
      showToast(`Session #${created.id} created!`, "success");
      alertEl.className = "alert alert-success";
      alertEl.innerHTML = `
        <span>Session <strong>#${created.id}</strong> (${escapeHtml(created.topic)}) created and assigned to ${checked.length} students.</span>
        <a class="btn btn-primary btn-sm" style="margin-left:auto;" href="/room?session_id=${created.id}">Enter Live Room</a>
      `;
      alertEl.classList.remove("hidden");
      await loadSessions();
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  });

  sampleBtn.addEventListener("click", async () => {
    sampleBtn.disabled = true;
    try {
      const res = await apiFetch("/api/sessions/sample-evaluate", { method: "POST" });
      showToast(`Sample session #${res.session_id} evaluating...`, "info");
      await loadSessions();
      startPolling();
      openReview(res.session_id);
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    } finally {
      sampleBtn.disabled = false;
    }
  });

  publishBtn.addEventListener("click", async () => {
    if (!activeReviewSessionId) return;
    try {
      const res = await apiFetch(`/api/sessions/${activeReviewSessionId}/publish`, { method: "POST" });
      showToast(`Published ${res.published_count} evaluations!`, "success");
      await openReview(activeReviewSessionId, false);
      await loadSessions();
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  });

  async function loadSessions() {
    try {
      const sessions = await apiFetch("/api/sessions");
      document.getElementById("kpi-total").textContent = sessions.length;
      document.getElementById("kpi-active").textContent = sessions.filter((s) => s.status !== "ended").length;
      document.getElementById("kpi-eval").textContent = sessions.filter((s) => s.eval_status === "completed").length;

      if (!sessions.length) {
        sessionsEl.innerHTML = `
          <div class="empty-state">
            <strong>No GD sessions yet</strong>
            Create a session above or click "Run Sample Data Evaluation" to try the AI evaluator immediately.
          </div>
        `;
        return;
      }

      let anyRunning = false;
      sessionsEl.innerHTML = "";
      sessions.forEach((s) => {
        if (["pending", "transcribing", "evaluating"].includes(s.eval_status)) {
          anyRunning = true;
        }
        const recCount = (s.students || []).filter((st) => st.has_recording > 0).length;
        const consentCount = (s.students || []).filter((st) => st.consent_given > 0).length;
        const assignedText = (s.students || []).map((st) => st.student_id).join(", ");

        const div = document.createElement("div");
        div.className = "session-item";
        div.innerHTML = `
          <div class="session-header">
            <div>
              <div class="session-topic">${escapeHtml(s.topic)}</div>
              <div class="muted">
                Session #${s.id} &middot; ${s.duration_minutes} min &middot;
                Room: <code>${escapeHtml(s.room_name)}</code> &middot;
                Students: <strong>${escapeHtml(assignedText)}</strong>
              </div>
              <div class="muted" style="margin-top:4px;">
                Consents: <strong>${consentCount}/${s.students.length}</strong> &middot;
                Recordings: <strong>${recCount}/${s.students.length}</strong>
                ${s.eval_error ? `<span style="color:var(--danger); display:block; margin-top:4px;">Error: ${escapeHtml(s.eval_error)}</span>` : ""}
              </div>
            </div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              ${statusBadge(s.status)}
              ${statusBadge(s.eval_status)}
            </div>
          </div>
          <div class="row-actions no-print">
            ${
              s.status !== "ended"
                ? `<a class="btn btn-primary btn-sm" href="/room?session_id=${s.id}">Enter Live Room</a>
                   <button class="btn btn-danger btn-sm" data-end="${s.id}">End Session</button>`
                : ""
            }
            ${
              s.status === "ended" && !["pending", "transcribing", "evaluating"].includes(s.eval_status)
                ? `<button class="btn btn-primary btn-sm" data-eval="${s.id}">${
                    s.eval_status === "completed" ? "Re-run Evaluation" : "Evaluate"
                  }</button>`
                : ""
            }
            <button class="btn btn-secondary btn-sm" data-review="${s.id}">Review &amp; Export</button>
          </div>
        `;

        const endBtn = div.querySelector(`[data-end="${s.id}"]`);
        if (endBtn) {
          endBtn.addEventListener("click", async () => {
            try {
              await apiFetch(`/api/sessions/${s.id}/end`, { method: "POST" });
              showToast(`Session #${s.id} ended. Uploads triggered.`, "info");
              await loadSessions();
            } catch (err) {
              showBanner(alertEl, err.message, "error");
            }
          });
        }

        const evalBtn = div.querySelector(`[data-eval="${s.id}"]`);
        if (evalBtn) {
          evalBtn.addEventListener("click", async () => {
            try {
              await apiFetch(`/api/sessions/${s.id}/evaluate`, { method: "POST" });
              showToast(`Evaluation started for session #${s.id}.`, "info");
              await loadSessions();
              startPolling();
              openReview(s.id);
            } catch (err) {
              showBanner(alertEl, err.message, "error");
            }
          });
        }

        div.querySelector(`[data-review="${s.id}"]`).addEventListener("click", () => openReview(s.id));
        sessionsEl.appendChild(div);
      });

      if (anyRunning) {
        startPolling();
      } else {
        stopPolling();
      }
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(async () => {
      await loadSessions();
      if (activeReviewSessionId) {
        await openReview(activeReviewSessionId, false);
      }
    }, 2500);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  async function openReview(sessionId, scroll = true) {
    activeReviewSessionId = sessionId;
    exportCsvBtn.href = `/api/sessions/${sessionId}/export?format=csv`;
    exportJsonBtn.href = `/api/sessions/${sessionId}/export?format=json`;
    try {
      const s = await apiFetch(`/api/sessions/${sessionId}`);
      reviewTitle.textContent = `Session #${s.id}: ${s.topic}`;
      reviewStatus.innerHTML = `Session ${statusBadge(s.status)} &nbsp; Evaluation ${statusBadge(s.eval_status)} ${
        s.eval_error ? `<span style="color:var(--danger); margin-left:8px;">${escapeHtml(s.eval_error)}</span>` : ""
      }`;

      if (!s.transcript || !s.transcript.length) {
        transcriptBox.innerHTML = `<div class="muted">No transcript segments yet.</div>`;
      } else {
        transcriptBox.innerHTML = s.transcript
          .map(
            (seg) => `
          <div class="transcript-line">
            <span class="transcript-time">${formatSeconds(seg.start_sec)} – ${formatSeconds(seg.end_sec)}</span>
            <span class="transcript-speaker">${escapeHtml(seg.student_id)}</span>
            <span>${escapeHtml(seg.text)}</span>
          </div>
        `
          )
          .join("");
      }

      if (!s.evaluations || !s.evaluations.length) {
        evalsContainer.innerHTML = `<div class="empty-state"><strong>No evaluations generated yet</strong>${
          ["pending", "transcribing", "evaluating"].includes(s.eval_status)
            ? "Evaluation is currently running in the background..."
            : 'Click "Evaluate" once audio recordings are uploaded.'
        }</div>`;
        publishBtn.disabled = true;
      } else {
        publishBtn.disabled = false;
        evalsContainer.innerHTML = "";
        s.evaluations.forEach((ev) => {
          const card = document.createElement("div");
          card.className = "eval-card";
          const ai = ev.ai_scores;
          const fin = ev.final_scores;
          const q = ev.evidence_quotes;

          const rowHtml = (label, field, quoteText, isCode = false) => `
            <tr>
              <td><strong>${label}</strong>${isCode ? ' <span class="muted">(code)</span>' : ""}</td>
              <td>${scoreBarHtml(ai[field])}</td>
              <td><input class="score-input" type="number" min="1" max="5" data-field="${field}" value="${fin[field]}" /></td>
              <td>${isCode ? `<span class="muted">${quoteText}</span>` : `<div class="quote-box">${escapeHtml(quoteText)}</div>`}</td>
            </tr>
          `;

          card.innerHTML = `
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:14px;">
              <div>
                <strong style="font-size:1.02rem;">${escapeHtml(ev.student_id)}</strong>
                <span class="muted">&mdash; ${escapeHtml(ev.student_name || "")}</span>
                ${ev.insufficient_data ? `<span class="badge badge-amber" style="margin-left:8px;">Insufficient Data</span>` : ""}
              </div>
              <div class="muted">
                <strong>${ev.speaking_seconds}s</strong> &middot;
                <strong>${ev.turns}</strong> turns &middot;
                <strong>${ev.words}</strong> words &nbsp;
                ${statusBadge(ev.status)}
              </div>
            </div>

            <div class="table-wrap">
              <table>
                <thead>
                  <tr><th>Criterion</th><th>AI / Code</th><th>Final (1–5)</th><th>Evidence Quote</th></tr>
                </thead>
                <tbody>
                  ${rowHtml("Content Relevance", "content_relevance", q.content_relevance)}
                  ${rowHtml("Clarity of Ideas", "clarity_of_ideas", q.clarity_of_ideas)}
                  ${rowHtml("Listening &amp; Response", "listening_and_response", q.listening_and_response)}
                  ${rowHtml("Leadership", "leadership", q.leadership)}
                  ${rowHtml("Participation", "participation", "Calculated in code from speaking seconds, turns, and words.", true)}
                </tbody>
              </table>
            </div>

            <div class="grid-2" style="margin-top:14px;">
              <div class="status-row" style="display:block;">
                <strong style="color:var(--success);">Strengths</strong>
                <ul class="feedback-list">${ev.strengths.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
              </div>
              <div class="status-row" style="display:block;">
                <strong style="color:var(--warning);">Improvements</strong>
                <ul class="feedback-list">${ev.improvements.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
              </div>
            </div>

            <div class="row-actions no-print">
              <button class="btn btn-primary btn-sm" data-save="${ev.student_id}">Save Edits</button>
              <span class="muted" data-save-msg="${ev.student_id}"></span>
            </div>
          `;

          card.querySelector(`[data-save="${ev.student_id}"]`).addEventListener("click", async () => {
            const finalScores = {};
            card.querySelectorAll(".score-input").forEach((inp) => {
              finalScores[inp.dataset.field] = Number(inp.value);
            });
            const msgEl = card.querySelector(`[data-save-msg="${ev.student_id}"]`);
            try {
              await apiFetch(`/api/sessions/${sessionId}/evaluations/${ev.student_id}`, {
                method: "PUT",
                body: { final_scores: finalScores },
              });
              msgEl.textContent = "Saved!";
              msgEl.style.color = "var(--success)";
              showToast(`Saved final scores for ${ev.student_id}.`, "success");
            } catch (err) {
              msgEl.textContent = err.message;
              msgEl.style.color = "var(--danger)";
            }
          });

          evalsContainer.appendChild(card);
        });
      }

      reviewCard.classList.remove("hidden");
      if (scroll) {
        reviewCard.scrollIntoView({ behavior: "smooth" });
      }
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  await Promise.all([loadUsersForForm(), loadSettings(), loadSessions()]);
});
