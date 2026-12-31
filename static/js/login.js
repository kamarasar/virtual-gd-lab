document.addEventListener("DOMContentLoaded", async () => {
  const alertEl = document.getElementById("login-alert");
  const staffList = document.getElementById("staff-list");
  const studentList = document.getElementById("student-list");

  async function loginAs(userId) {
    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        body: { user_id: userId },
      });
      if (res.user.role === "staff") {
        window.location.href = "/staff";
      } else {
        window.location.href = "/student";
      }
    } catch (err) {
      showBanner(alertEl, err.message, "error");
    }
  }

  function makeTile(user) {
    const btn = document.createElement("button");
    btn.className = "user-tile";
    btn.type = "button";
    const isStaff = user.role === "staff";
    btn.innerHTML = `
      <span class="tile-avatar ${isStaff ? "staff" : ""}">${escapeHtml(getInitials(user.name))}</span>
      <div>
        <div class="name">${escapeHtml(user.name)}</div>
        <div class="meta">${escapeHtml(user.id)} &middot; ${isStaff ? "Faculty" : "Student"}</div>
      </div>
    `;
    btn.addEventListener("click", () => loginAs(user.id));
    return btn;
  }

  try {
    const users = await apiFetch("/api/users");
    users.forEach((u) => {
      if (u.role === "staff") {
        staffList.appendChild(makeTile(u));
      } else {
        studentList.appendChild(makeTile(u));
      }
    });
  } catch (err) {
    showBanner(alertEl, `Could not load seeded users: ${err.message}`, "error");
  }
});
