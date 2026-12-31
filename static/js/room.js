document.addEventListener("DOMContentLoaded", async () => {
  const params = new URLSearchParams(window.location.search);
  const sessionId = Number(params.get("session_id"));

  const alertEl = document.getElementById("room-alert");
  const userLabel = document.getElementById("user-label");
  const userAvatar = document.getElementById("user-avatar");
  const topicEl = document.getElementById("room-topic");
  const metaEl = document.getElementById("room-meta");
  const timerEl = document.getElementById("room-timer");
  const gridEl = document.getElementById("participant-grid");
  const muteBtn = document.getElementById("mute-btn");
  const endSessionBtn = document.getElementById("end-session-btn");
  const leaveBtn = document.getElementById("leave-btn");
  const retryBtn = document.getElementById("retry-upload-btn");
  const uploadStatusEl = document.getElementById("upload-status");
  const audioContainer = document.getElementById("audio-container");
  const dashboardLink = document.getElementById("dashboard-link");
  const modeBadge = document.getElementById("room-mode-badge");

  if (!sessionId) {
    showBanner(alertEl, "Missing session_id in URL.", "error");
    return;
  }

  let currentUser = null;
  let isStaff = false;
  let room = null;
  let micEnabled = true;
  let mediaStream = null;
  let mediaRecorder = null;
  let recordedChunks = [];
  let recordedBlob = null;
  let startOffsetSec = 0;
  let sessionStartedAtMs = Date.now();
  let clockSkewMs = 0; // server_now_ms - client_now_ms
  let durationSec = 600;
  let timerInterval = null;
  let statusPollInterval = null;
  let hasLeft = false;

  const participantMap = new Map(); // identity -> { identity, name, isSpeaking }

  function renderParticipants() {
    gridEl.innerHTML = "";
    participantMap.forEach((p) => {
      const card = document.createElement("div");
      card.className = `participant-card${p.isSpeaking ? " speaking" : ""}`;
      const initials = (p.name || p.identity)
        .split(" ")
        .map((w) => w[0])
        .join("")
        .slice(0, 2)
        .toUpperCase();
      card.innerHTML = `
        <div class="avatar">${escapeHtml(initials)}</div>
        <div style="font-weight:700;">${escapeHtml(p.name || p.identity)}</div>
        <div class="muted">${escapeHtml(p.identity)}${p.identity === currentUser?.id ? " (You)" : ""}</div>
        <div class="speaking-pill">${p.isSpeaking ? "Speaking..." : "Listening"}</div>
      `;
      gridEl.appendChild(card);
    });
  }

  function updateTimer() {
    const serverNowMs = Date.now() + clockSkewMs;
    const elapsedSec = Math.max(0, Math.floor((serverNowMs - sessionStartedAtMs) / 1000));
    const remaining = Math.max(0, durationSec - elapsedSec);
    timerEl.textContent = `${formatSeconds(elapsedSec)} / ${formatSeconds(durationSec)}`;
    if (remaining === 0 && !hasLeft) {
      metaEl.textContent = "Scheduled time reached — waiting for staff to end session or click Leave & Upload.";
    }
  }

  async function startLocalRecording() {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm"];
    const mimeType = mimeCandidates.find((m) => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || "";

    recordedChunks = [];
    mediaRecorder = mimeType ? new MediaRecorder(mediaStream, { mimeType }) : new MediaRecorder(mediaStream);

    mediaRecorder.addEventListener("dataavailable", (e) => {
      if (e.data && e.data.size > 0) {
        recordedChunks.push(e.data);
      }
    });

    // Compute exact offset from server session start time using clock sync
    const recorderStartServerMs = Date.now() + clockSkewMs;
    startOffsetSec = Math.max(0, (recorderStartServerMs - sessionStartedAtMs) / 1000);
    mediaRecorder.start(1000);
    metaEl.textContent = `Audio-only room · Recording started at +${startOffsetSec.toFixed(1)}s offset`;
  }

  function stopLocalRecording() {
    return new Promise((resolve) => {
      if (!mediaRecorder || mediaRecorder.state === "inactive") {
        resolve(recordedBlob);
        return;
      }
      mediaRecorder.addEventListener(
        "stop",
        () => {
          const type = mediaRecorder.mimeType || "audio/webm";
          recordedBlob = new Blob(recordedChunks, { type });
          if (mediaStream) {
            mediaStream.getTracks().forEach((t) => t.stop());
          }
          resolve(recordedBlob);
        },
        { once: true }
      );
      mediaRecorder.stop();
    });
  }

  async function uploadRecordingWithRetry(maxAttempts = 3) {
    if (!recordedBlob || recordedBlob.size === 0) {
      uploadStatusEl.textContent = "No audio data captured to upload.";
      return;
    }

    retryBtn.classList.add("hidden");
    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      try {
        uploadStatusEl.textContent = `Uploading recording (attempt ${attempt}/${maxAttempts})...`;
        const form = new FormData();
        form.append("audio", recordedBlob, `${currentUser.id}.webm`);
        form.append("start_offset_sec", String(startOffsetSec.toFixed(3)));

        const res = await apiFetch(`/api/sessions/${sessionId}/recordings`, {
          method: "POST",
          body: form,
        });
        uploadStatusEl.textContent = `Recording uploaded successfully (${(res.size_bytes / 1024).toFixed(1)} KB, offset +${res.start_offset_sec}s).`;
        showBanner(alertEl, "Recording uploaded! You can return to your dashboard.", "success");
        return;
      } catch (err) {
        if (attempt < maxAttempts) {
          const delayMs = 1500 * Math.pow(2, attempt - 1);
          uploadStatusEl.textContent = `Upload failed (${err.message}). Retrying in ${(delayMs / 1000).toFixed(1)}s...`;
          await new Promise((r) => setTimeout(r, delayMs));
        } else {
          uploadStatusEl.textContent = `Upload failed after ${maxAttempts} attempts: ${err.message}`;
          showBanner(alertEl, "Upload failed. Click 'Retry Upload' to try again without losing your recording.", "error");
          retryBtn.classList.remove("hidden");
        }
      }
    }
  }

  async function leaveAndUpload(reason) {
    if (hasLeft) return;
    hasLeft = true;
    muteBtn.disabled = true;
    leaveBtn.disabled = true;
    if (endSessionBtn) endSessionBtn.disabled = true;
    clearInterval(timerInterval);
    clearInterval(statusPollInterval);

    showBanner(
      alertEl,
      reason || (isStaff ? "Leaving room..." : "Leaving room and uploading your recording..."),
      "info"
    );
    if (!isStaff) {
      try {
        await stopLocalRecording();
      } catch (e) {
        console.error("Stop recording error:", e);
      }
    }

    if (room) {
      try {
        await room.disconnect();
      } catch (e) {
        console.error("Room disconnect error:", e);
      }
    }

    if (!isStaff) {
      await uploadRecordingWithRetry(3);
    } else {
      uploadStatusEl.textContent = "Moderator left the room. Returning to dashboard...";
      setTimeout(() => {
        window.location.href = "/staff";
      }, 900);
    }
  }

  muteBtn.addEventListener("click", async () => {
    if (!room) return;
    micEnabled = !micEnabled;
    try {
      await room.localParticipant.setMicrophoneEnabled(micEnabled);
    } catch (e) {
      console.warn("Mute toggle failed:", e);
    }
    // Pause/resume local recorder tracks in sync with mute
    if (mediaStream) {
      mediaStream.getAudioTracks().forEach((t) => {
        t.enabled = micEnabled;
      });
    }
    muteBtn.textContent = micEnabled ? "Mute Mic" : "Unmute Mic";
    muteBtn.className = micEnabled ? "btn btn-secondary" : "btn btn-primary";
  });

  if (endSessionBtn) {
    endSessionBtn.addEventListener("click", async () => {
      try {
        endSessionBtn.disabled = true;
        await apiFetch(`/api/sessions/${sessionId}/end`, { method: "POST" });
        await leaveAndUpload("Session ended for all participants. Redirecting to dashboard...");
      } catch (err) {
        endSessionBtn.disabled = false;
        showBanner(alertEl, err.message, "error");
      }
    });
  }

  leaveBtn.addEventListener("click", () =>
    leaveAndUpload(isStaff ? "You left the room." : "You left the room. Uploading your recording...")
  );
  retryBtn.addEventListener("click", () => uploadRecordingWithRetry(3));

  // Main startup flow
  try {
    const me = await apiFetch("/api/auth/me");
    currentUser = me.user;
    isStaff = currentUser.role === "staff";
    if (dashboardLink) {
      dashboardLink.href = isStaff ? "/staff" : "/student";
      dashboardLink.textContent = isStaff ? "Faculty Dashboard" : "Student Dashboard";
    }
    if (isStaff) {
      if (modeBadge) {
        modeBadge.className = "badge badge-green";
        modeBadge.textContent = "Moderator";
      }
      leaveBtn.textContent = "Leave Room";
      leaveBtn.className = "btn btn-secondary";
      if (endSessionBtn) endSessionBtn.classList.remove("hidden");
    }
    userLabel.textContent = `${currentUser.name} (${currentUser.id})`;
    if (userAvatar) userAvatar.textContent = getInitials(currentUser.name);

    const joinData = await apiFetch(`/api/sessions/${sessionId}/join`, { method: "POST" });
    topicEl.textContent = joinData.topic;
    sessionStartedAtMs = joinData.session_started_at_ms;
    clockSkewMs = joinData.server_time_ms - Date.now();
    durationSec = joinData.duration_minutes * 60;

    timerInterval = setInterval(updateTimer, 1000);
    updateTimer();

    // Start local MediaRecorder for students only (moderators aren't graded/recorded)
    if (!isStaff) {
      try {
        await startLocalRecording();
      } catch (micErr) {
        showBanner(alertEl, `Microphone error: ${micErr.message}. Please allow microphone access.`, "error");
        leaveBtn.disabled = false;
        return;
      }
    } else {
      metaEl.textContent = `Audio-only room · Moderator view (room: ${joinData.room_name})`;
    }

    // Connect to LiveKit audio-only room
    if (!window.LivekitClient) {
      showBanner(alertEl, "LiveKit JS SDK failed to load from CDN. Check your internet connection.", "error");
      leaveBtn.disabled = false;
      return;
    }

    const { Room, RoomEvent } = window.LivekitClient;
    room = new Room({ adaptiveStream: false, dynacast: false });

    participantMap.set(currentUser.id, {
      identity: currentUser.id,
      name: currentUser.name,
      isSpeaking: false,
    });
    renderParticipants();

    room.on(RoomEvent.ParticipantConnected, (p) => {
      participantMap.set(p.identity, {
        identity: p.identity,
        name: p.name || p.identity,
        isSpeaking: false,
      });
      renderParticipants();
    });

    room.on(RoomEvent.ParticipantDisconnected, (p) => {
      participantMap.delete(p.identity);
      renderParticipants();
    });

    room.on(RoomEvent.ActiveSpeakersChanged, (speakers) => {
      const activeIds = new Set(speakers.map((s) => s.identity));
      participantMap.forEach((p, id) => {
        p.isSpeaking = activeIds.has(id);
      });
      renderParticipants();
    });

    room.on(RoomEvent.TrackSubscribed, (track) => {
      if (track.kind === "audio") {
        const audioEl = track.attach();
        audioContainer.appendChild(audioEl);
      }
    });

    room.on(RoomEvent.TrackUnsubscribed, (track) => {
      track.detach().forEach((el) => el.remove());
    });

    try {
      await room.connect(joinData.livekit_url, joinData.token);
      if (!isStaff) {
        await room.localParticipant.setMicrophoneEnabled(true);
      } else {
        // Moderators join muted by default until they unmute
        micEnabled = false;
        muteBtn.textContent = "Unmute Mic";
        muteBtn.className = "btn btn-primary";
        try {
          await room.localParticipant.setMicrophoneEnabled(false);
        } catch (e) {
          console.warn("Moderator mic init skipped:", e);
        }
      }
      room.remoteParticipants.forEach((p) => {
        participantMap.set(p.identity, {
          identity: p.identity,
          name: p.name || p.identity,
          isSpeaking: false,
        });
      });
      renderParticipants();
      showBanner(
        alertEl,
        isStaff
          ? "Connected as Moderator. Click 'Unmute Mic' to speak or monitor students live."
          : "Connected to live audio room. Speak naturally; your mic is also being recorded.",
        "success"
      );
    } catch (lkErr) {
      showBanner(
        alertEl,
        isStaff
          ? `Could not connect to LiveKit server (${joinData.livekit_url}): ${lkErr.message}`
          : `Could not connect to LiveKit server (${joinData.livekit_url}). Make sure 'livekit-server --dev' is running. Local recording is still active.`,
        "warning"
      );
    }

    muteBtn.disabled = false;
    leaveBtn.disabled = false;

    // Poll session status so when staff clicks End Session, we auto-stop & upload
    statusPollInterval = setInterval(async () => {
      if (hasLeft) return;
      try {
        const st = await apiFetch(`/api/sessions/${sessionId}`);
        if (st.status === "ended") {
          await leaveAndUpload("Session ended by staff. Stopping recording and uploading...");
        }
      } catch (e) {
        // Ignore transient poll errors
      }
    }, 3000);
  } catch (err) {
    showBanner(alertEl, err.message, "error");
  }
});
