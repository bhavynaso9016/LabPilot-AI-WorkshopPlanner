"use strict";
const state = { token: sessionStorage.getItem("lp_token"), user: null, users: [] };
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// Workshop times are stored as lab-local wall-clock times, so they are shown as-is.
const fmt = (iso) => (iso ? new Date(iso.replace(/Z$/, "")).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "not scheduled");

async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  let payload;
  if (form) { payload = new URLSearchParams(form); }
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(path, { method, headers, body: payload });
  if (res.status === 401 && state.token) { logout(); throw new Error("Session expired, please sign in again."); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join("; ") : d || `Request failed (${res.status})`);
  }
  return data;
}

function setMsg(el, text, isError = false) { el.textContent = text; el.classList.toggle("error", isError); }

async function withButton(form, fn) {
  const btn = form.querySelector("button[type=submit]");
  btn.disabled = true;
  try { await fn(); } finally { btn.disabled = false; }
}

// --- auth ------------------------------------------------------------------------
$("#login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  withButton(e.target, async () => {
    try {
      const data = await api("/api/auth/token", { method: "POST", form: new FormData(e.target) });
      state.token = data.access_token; sessionStorage.setItem("lp_token", state.token);
      await boot();
    } catch (err) { setMsg($("#auth-msg"), err.message, true); }
  });
});

$("#register-form").addEventListener("submit", (e) => {
  e.preventDefault();
  withButton(e.target, async () => {
    try {
      const f = Object.fromEntries(new FormData(e.target));
      await api("/api/auth/register", { method: "POST", body: f });
      setMsg($("#auth-msg"), "Account created. You can sign in now.");
      e.target.reset();
    } catch (err) { setMsg($("#auth-msg"), err.message, true); }
  });
});

function logout() {
  state.token = null; state.user = null; sessionStorage.removeItem("lp_token");
  $("#app").classList.add("hidden"); $("#userbox").classList.add("hidden"); $("#auth").classList.remove("hidden");
}
$("#logout").addEventListener("click", logout);

// --- tabs ------------------------------------------------------------------------
document.querySelectorAll(".tabs button").forEach((btn) => btn.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b === btn));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== `tab-${btn.dataset.tab}`));
  if (btn.dataset.tab === "dashboard") loadWorkshops();
  if (btn.dataset.tab === "integrations") loadIntegrations();
}));

// --- workshops ---------------------------------------------------------------------
async function loadWorkshops() {
  const list = $("#workshop-list");
  try {
    const items = await api("/api/workshops");
    if (!items.length) { list.innerHTML = `<p class="hint">No workshops yet. Use the Planner or the AI Agent to create one.</p>`; return; }
    const names = Object.fromEntries(state.users.map((u) => [u.id, u.full_name]));
    list.innerHTML = items.map((w) => `
      <div class="item">
        <div>
          <strong>${esc(w.title)}</strong><span class="badge ${w.status}">${w.status}</span>
          <div class="meta">${fmt(w.start)} · ${w.duration_minutes} min · ${esc(w.room?.name || "no room")} ·
            ${w.participant_ids.map((id) => esc(names[id] || `#${id}`)).join(", ") || "no participants"}</div>
          <ol class="agenda">${w.agenda.map((a) => `<li>${esc(a.title)} (${a.minutes} min)</li>`).join("")}</ol>
        </div>
        ${w.status !== "cancelled" && (w.organizer_id === state.user.id || state.user.role === "admin")
          ? `<button class="ghost" data-cancel="${w.id}">Cancel</button>` : ""}
      </div>`).join("");
    list.querySelectorAll("[data-cancel]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      try { await api(`/api/workshops/${b.dataset.cancel}/cancel`, { method: "POST" }); loadWorkshops(); }
      catch (err) { alertInline(list, err.message); b.disabled = false; }
    }));
  } catch (err) { alertInline(list, err.message); }
}
function alertInline(el, text) { el.insertAdjacentHTML("afterbegin", `<p class="msg error">${esc(text)}</p>`); }

// --- planner -----------------------------------------------------------------------
$("#plan-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, msg = $("#plan-msg"), box = $("#suggestions");
  withButton(f, async () => {
    box.innerHTML = "";
    try {
      const participant_ids = [...f.participants.selectedOptions].map((o) => Number(o.value));
      const workshop = await api("/api/workshops", { method: "POST", body: {
        title: f.title.value, goal: f.goal.value, duration_minutes: Number(f.duration.value), participant_ids,
        required_equipment: f.equipment.value.split(",").map((s) => s.trim()).filter(Boolean) } });
      const slots = await api("/api/planner/suggest", { method: "POST", body: {
        duration_minutes: workshop.duration_minutes, participant_ids, earliest: f.earliest.value, latest: f.latest.value,
        required_equipment: f.equipment.value.split(",").map((s) => s.trim()).filter(Boolean) } });
      if (!slots.length) { setMsg(msg, `Draft #${workshop.id} saved, but no free slot fits everyone in this window.`, true); return; }
      setMsg(msg, `Draft #${workshop.id} saved with a ${workshop.agenda.length}-item agenda. Pick a slot:`);
      box.innerHTML = slots.map((s, i) => `
        <div class="item"><div><strong>${fmt(s.start)}</strong> · ${esc(s.room.name)} (${s.room.capacity} seats)
          <div class="meta">score ${s.score} · ${s.reasons.map(esc).join(" · ")}</div></div>
          <button data-slot="${i}">Book</button></div>`).join("");
      box.querySelectorAll("[data-slot]").forEach((b) => b.addEventListener("click", async () => {
        const s = slots[Number(b.dataset.slot)];
        b.disabled = true;
        try {
          await api(`/api/workshops/${workshop.id}/schedule`, { method: "POST", body: { start: s.start, room_id: s.room.id } });
          setMsg(msg, `Booked "${workshop.title}" on ${fmt(s.start)}. Calendar event created.`); box.innerHTML = "";
        } catch (err) { setMsg(msg, err.message, true); b.disabled = false; }
      }));
    } catch (err) { setMsg(msg, err.message, true); }
  });
});

// --- agent -------------------------------------------------------------------------
function bubble(text, who, steps) {
  const div = document.createElement("div");
  div.className = `bubble ${who}`;
  div.textContent = text;
  if (steps?.length) {
    const s = document.createElement("div");
    s.className = "steps";
    s.textContent = "Tools used: " + steps.map((x) => x.tool).join(" → ");
    div.appendChild(s);
  }
  $("#chat").appendChild(div); $("#chat").scrollTop = $("#chat").scrollHeight;
}
$("#chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = e.target.message, text = input.value.trim();
  if (!text) return;
  bubble(text, "user"); input.value = "";
  withButton(e.target, async () => {
    try {
      const r = await api("/api/agent/chat", { method: "POST", body: { message: text } });
      bubble(r.reply, "bot", r.steps);
    } catch (err) { bubble(`Error: ${err.message}`, "bot"); }
  });
});

// --- integrations --------------------------------------------------------------------
async function loadIntegrations() {
  const list = $("#integration-list"), canSee = state.user.role !== "member";
  $("#import-btn").classList.toggle("hidden", state.user.role !== "admin");
  if (!canSee) { list.innerHTML = `<p class="hint">Integrations are visible to organizers and admins.</p>`; return; }
  try {
    const items = await api("/api/integrations");
    list.innerHTML = items.map((i) => `<div class="item"><div><strong>${esc(i.name)}</strong><span class="badge">${esc(i.mode)}</span>
      <div class="meta">${i.healthy ? "✔" : "✖"} ${esc(i.detail)}</div></div></div>`).join("");
    const logs = await api("/api/integrations/logs?limit=30");
    $("#log-table tbody").innerHTML = logs.map((l) => `<tr><td>${fmt(l.created_at)}</td><td>${esc(l.connector)}</td>
      <td>${esc(l.action)}</td><td>${esc(l.status)}</td><td>${esc(l.detail)}</td></tr>`).join("");
  } catch (err) { alertInline(list, err.message); }
}
$("#import-btn").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try { const r = await api("/api/integrations/graph/import-availability?days=14", { method: "POST" });
    setMsg($("#int-msg"), `Imported ${r.imported} busy slot(s).`); loadIntegrations(); }
  catch (err) { setMsg($("#int-msg"), err.message, true); }
  finally { e.target.disabled = false; }
});

// --- boot ----------------------------------------------------------------------------
async function boot() {
  if (!state.token) return;
  try {
    state.user = await api("/api/auth/me");
    state.users = await api("/api/users");
  } catch { logout(); return; }
  $("#whoami").textContent = `${state.user.full_name} (${state.user.role})`;
  $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden"); $("#userbox").classList.remove("hidden");
  const sel = $("#plan-form").participants;
  sel.innerHTML = state.users.filter((u) => u.id !== state.user.id && u.is_active)
    .map((u) => `<option value="${u.id}">${esc(u.full_name)} &lt;${esc(u.email)}&gt;</option>`).join("");
  const today = new Date(), inTwoWeeks = new Date(Date.now() + 14 * 864e5);
  $("#plan-form").earliest.value = today.toISOString().slice(0, 10);
  $("#plan-form").latest.value = inTwoWeeks.toISOString().slice(0, 10);
  loadWorkshops();
}
boot();
