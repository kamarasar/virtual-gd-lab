document.addEventListener("DOMContentLoaded", async () => {
  const alertEl = document.getElementById("student-alert");
  const userLabel = document.getElementById("user-label");
  const userAvatar = document.getElementById("user-avatar");
  const sessionsEl = document.getElementById("sessions-container");
  const resultCard = document.getElementById("result-card");
  const resultContent = document.getElementById("result-content");

  document.getElementById("logout-btn").addEventListener("click", logout);
  document.getElementById("refresh-btn").addEventListener("click", loadSessions);
  document.getElementById("close-result-btn").addEventListener("click", () => {
    resultCard.classList.add("hidden");
  });

  let currentUser = null;
  try {
    const me = await apiFetch("/api/auth/me");
    currentUser = me.user;
    if (currentUser.role !== "student") {
      window.location.href = "/staff";
      return;
    }
    userLabel.textContent = `${currentUser.name} (${currentUser.id})`;
    userAvatar.textContent = getInitials(currentUser.name);
  } catch (err) {
    window.location.href = "/";
    return;
  }

  async function loadSessions() {
    try {
      const sessions = await apiFetch("/api/sessions");
      document.getElementById("kpi-assigned").textContent = sessions.length;
      document.getElementById("kpi-open").textContent = sessions.filter((s) => s.status !== "ended").length;
      document.getElementById("kpi-uploaded").textContent = sessions.filter((s) => s.has_recording > 0).length;
      document.getElementById("kpi-published").textContent = sessions.filter((s) => s.my_eval_status === "published").length;

      if (!sessions.length) {
        sessionsEl.innerHTML = `
          <div class="empty-state">
            <strong>No sessions assigned yet</strong>
            When your faculty assigns you to a group discussion, it will appear here.
          </div>
        `;
        return;
      }

      sessionsEl.innerHTML = "";
      sessions.forEach((s) => {
        const div = document.createElement("div");
        div.className = "session-item";
        const consented = Boolean(s.consent_given);
        const canJoin = s.status !== "ended" && consented;
        const resultPublished = s.my_eval_status === "published";

        div.innerHTML = `
          <div class="session-header">
            <div>
              <div class="session-topic">${escapeHtml(s.topic)}</div>
              <div class="muted">
                Session #${s.id} &middot; ${s.duration_minutes} min &middot;
                Recording: <strong>${s.has_recording ? "Uploaded" : "Pending"}</strong>
              </div>
            </div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              ${statusBadge(s.status)}
              ${resultPublished ? statusBadge("published") : ""}
            </div>
          </div>

          <div class="row-actions">
            <label style="display:inline-flex; align-items:center; gap:8px; font-size:0.86rem; cursor:pointer; color:var(--text-secondary);">
              <input type="checkbox" data-consent="${s.id}" ${consented ? "checked" : ""} ${s.status === "ended" ? "disabled" : ""} />
              I consent to local microphone recording for GD transcription &amp; evaluation.
            </label>
          </div>

          <div class="row-actions">
            <button class="btn btn-primary btn-sm" data-join="${s.id}" ${canJoin ? "" : "disabled"}>
              Join Audio Room
            </button>
            ${
              resultPublished
                ? `<button class="btn btn-success btn-sm" data-view-result="${s.id}">View My Result</button>`
                : `<span class="muted">${s.status === "ended" ? "Evaluation not published yet." : ""}</span>`
            }
          </div>
        `;

        const consentBox = div.querySelector(`[data-consent="${s.id}"]`);
        consentBox.addEventListener("change", async (e) => {
          try {
            await apiFetch(`/api/sessions/${s.id}/consent`, {
              method: "POST",
              body: { consent: e.target.checked },
            });
            showToast(e.target.checked ? "Recording consent saved." : "Consent withdrawn.", "success");
            await loadSessions();
          } catch (err) {
            showBanner(alertEl, err.message, "error");
            e.target.checked = !e.target.checked;
          }
        });

        div.querySelector(`[data-join="${s.id}"]`).addEventListener("click", () => {
          window.location.href = `/room?session_id=${s.id}`;
        });

        const resBtn = div.querySelector(`[data-view-result="${s.id}"]`);
        if (resBtn) {
          resBtn.addEventListener("click", () => viewMyResult(s.id));
        }

        sessionsEl.appendChild(div);
      });
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  async function viewMyResult(sessionId) {
    try {
      const r = await apiFetch(`/api/sessions/${sessionId}/my-result`);
      const scores = r.final_scores;
      const quotes = r.evidence_quotes;
      const avg = (
        (scores.content_relevance +
          scores.clarity_of_ideas +
          scores.listening_and_response +
          scores.leadership +
          scores.participation) /
        5
      ).toFixed(1);

      resultContent.innerHTML = `
        <div class="status-row" style="margin-bottom:16px;">
          <div>
            <strong>${escapeHtml(r.topic)}</strong>
            <div class="muted">
              Speaking: <strong>${r.speaking_seconds}s</strong> &middot;
              Turns: <strong>${r.turns}</strong> &middot;
              Words: <strong>${r.words}</strong>
              ${r.insufficient_data ? ` &middot; <span class="badge badge-amber">Insufficient Data</span>` : ""}
            </div>
          </div>
          <div style="text-align:right;">
            <div class="kpi-label">Overall Avg</div>
            <div style="font-size:1.4rem; font-weight:800; color:var(--primary);">${avg} / 5</div>
          </div>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Criterion</th><th>Score</th><th>Evidence Quote</th></tr>
            </thead>
            <tbody>
              <tr>
                <td><strong>Content Relevance</strong></td>
                <td>${scoreBarHtml(scores.content_relevance)}</td>
                <td><div class="quote-box">${escapeHtml(quotes.content_relevance)}</div></td>
              </tr>
              <tr>
                <td><strong>Clarity of Ideas</strong></td>
                <td>${scoreBarHtml(scores.clarity_of_ideas)}</td>
                <td><div class="quote-box">${escapeHtml(quotes.clarity_of_ideas)}</div></td>
              </tr>
              <tr>
                <td><strong>Listening &amp; Response</strong></td>
                <td>${scoreBarHtml(scores.listening_and_response)}</td>
                <td><div class="quote-box">${escapeHtml(quotes.listening_and_response)}</div></td>
              </tr>
              <tr>
                <td><strong>Leadership</strong></td>
                <td>${scoreBarHtml(scores.leadership)}</td>
                <td><div class="quote-box">${escapeHtml(quotes.leadership)}</div></td>
              </tr>
              <tr>
                <td><strong>Participation</strong> <span class="muted">(code)</span></td>
                <td>${scoreBarHtml(scores.participation)}</td>
                <td><span class="muted">Computed from speaking time (${r.speaking_seconds}s), turns (${r.turns}), and words (${r.words}).</span></td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="grid-2" style="margin-top:18px;">
          <div class="status-row" style="display:block;">
            <strong style="color:var(--success);">Strengths</strong>
            <ul class="feedback-list">${r.strengths.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
          </div>
          <div class="status-row" style="display:block;">
            <strong style="color:var(--warning);">Areas to Improve</strong>
            <ul class="feedback-list">${r.improvements.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>
          </div>
        </div>
      `;
      resultCard.classList.remove("hidden");
      resultCard.scrollIntoView({ behavior: "smooth" });
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  await loadSessions();
});
