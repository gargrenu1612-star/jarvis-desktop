/* JARVIS HUD — talks ONLY to the local daemon API. No OS commands in browser JS. */
const $ = s => document.querySelector(s);
let token = (window.JARVIS_CONFIG && window.JARVIS_CONFIG.token) || localStorage.getItem("jarvisToken") || "";
let mode = "chat", paused = false, attachment = null;

async function api(path, opts = {}) {
  const r = await fetch(path, {headers: {"Content-Type": "application/json", "X-Jarvis-Token": token}, ...opts});
  if (r.status === 401) { token = prompt("JARVIS daemon token (see data/token.txt):") || ""; localStorage.setItem("jarvisToken", token); return api(path, opts); }
  return r.json().catch(() => ({}));
}
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function addMsg(who, text) {
  const d = document.createElement("div"); d.className = "msg " + (who === "You" ? "user" : "bot");
  d.innerHTML = `<div class="who">${esc(who)}</div><div>${esc(text)}</div>`;
  $("#feed").appendChild(d); d.scrollIntoView({behavior: "smooth"}); return d;
}
function speak(text) {
  if ($("#ttsToggle").checked && "speechSynthesis" in window) {
    speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text.slice(0, 400)));
  }
}
function addStep(step) {
  const d = document.createElement("div");
  d.className = "card" + (step.tier === "high" ? " high" : "") + (step.status === "error" ? " error" : "");
  const res = step.result || {};
  const body = res.summary || step.error || step.preview || "";
  let img = "";
  if (res.data && res.data.url) img = `<img src="${res.data.url}?token=${encodeURIComponent(token)}" alt="screenshot">`;
  d.innerHTML = `<div><span class="tool">${esc(step.tool)}</span> <span class="pill">${esc(step.tier || "")}</span>
    <span class="pill ${esc(step.status)}">${esc(step.status)}</span></div>
    <pre>${esc(JSON.stringify(step.args || {}, null, 1))}</pre>
    ${step.preview ? `<pre>${esc(step.preview)}</pre>` : ""}
    <div>${esc(body)}</div>${img}<div class="row"></div>`;
  const row = d.querySelector(".row");
  const btn = (label, fn, cls = "") => { const b = document.createElement("button"); b.textContent = label; b.className = cls; b.onclick = fn; row.appendChild(b); return b; };
  if (step.status === "approval_required") {
    btn("Approve once", async () => { const r = await api(`/api/approvals/${step.approval_id}/approve`, {method: "POST", body: "{}"});
      d.querySelector(".pill.ok, .pill.approval_required")?.remove(); (r.steps || []).forEach(addStep); refreshAudit(); });
    btn("Deny", async () => { await api(`/api/approvals/${step.approval_id}/deny`, {method: "POST", body: "{}"});
      d.querySelector(".pill").textContent = "denied"; }, "danger");
  }
  if (step.undo) btn("↩ Undo", async () => { const r = await api("/api/tools/invoke", {method: "POST",
    body: JSON.stringify({tool: step.undo.tool, args: step.undo.args, mode: "auto-safe", approved: true})});
    addStep(r.step); refreshAudit(); });
  if (step.status === "error") btn("Retry", async () => {
    const r = await api("/api/tools/invoke", {method: "POST", body: JSON.stringify({tool: step.tool, args: step.args, mode})});
    addStep(r.step); });
  $("#feed").appendChild(d); d.scrollIntoView({behavior: "smooth"});
}
function handleResult(r, fallbackReply = "") {
  if (!r) return;
  if (r.error) return addMsg("JARVIS", "⚠ " + r.error);
  const reply = r.reply || (r.workflow && r.workflow.note) || fallbackReply;
  if (reply) { addMsg("JARVIS", reply); speak(reply); }
  (r.steps || []).forEach(addStep);
  if (r.workflow && r.workflow.preview_moves) {
    const pre = document.createElement("div"); pre.className = "card";
    pre.innerHTML = `<strong>Cleanup preview (${r.workflow.preview_moves.length} moves)</strong><pre>` +
      esc(r.workflow.preview_moves.map(m => `${m.src} → ${m.dst}`).join("\n") || "(nothing to move)") + `</pre><div class="row"></div>`;
    const row = pre.querySelector(".row");
    const b = document.createElement("button"); b.textContent = "Execute these moves";
    b.onclick = async () => { const rr = await api(`/api/plans/${r.plan_id}/execute`, {method: "POST", body: "{}"}); handleResult(rr); refreshAudit(); };
    row.appendChild(b); $("#feed").appendChild(pre);
  }
  if (r.plan_id && r.steps && r.steps.some(s => s.status === "planned")) {
    const d = document.createElement("div"); d.className = "card";
    d.innerHTML = `<div>Plan ready — nothing executed yet.</div><div class="row"></div>`;
    const b = document.createElement("button"); b.textContent = "▶ Execute plan";
    b.onclick = async () => { const rr = await api(`/api/plans/${r.plan_id}/execute`, {method: "POST", body: "{}"}); handleResult(rr); refreshAudit(); };
    d.querySelector(".row").appendChild(b); $("#feed").appendChild(d);
  }
  refreshAudit();
}
async function send(text) {
  if (!text.trim() && !attachment) return;
  const full = attachment ? `${text}\n[attachment ${attachment.name}]\n${attachment.text}` : text;
  addMsg("You", text); $("#msg").value = ""; attachment = null; $("#attachChip").textContent = "";
  addMsg("JARVIS", "Working…");
  const r = await api("/api/chat", {method: "POST", body: JSON.stringify({message: full, mode})});
  $("#feed").lastChild?.remove(); handleResult(r);
}
async function runWorkflow(id, dryRun = true) {
  addMsg("You", `▶ workflow: ${id}${dryRun ? " (dry-run)" : ""}`);
  const r = await api(`/api/workflows/${id}/run`, {method: "POST", body: JSON.stringify({dry_run: dryRun, mode})});
  handleResult(r, r.workflow?.note || "");
  if (id === "workspace_cleanup" && !dryRun) return;
}
async function refreshAudit() {
  if ($("#inspector").classList.contains("hidden")) return;
  const r = await api("/api/audit?limit=40");
  $("#auditView").innerHTML = (r.entries || []).slice().reverse().map(e =>
    `<div>${esc(e.ts?.slice(11, 19) || "")} <b>${esc(e.kind || "")}</b> ${esc(e.tool || "")} ${esc(e.status || "")}</div>`).join("") || "—";
}
async function health() {
  try {
    const r = await (await fetch("/api/health")).json();
    $("#statusDot").classList.toggle("on", !!r.ok); paused = !!r.paused;
    $("#providerBadge").textContent = (window.JARVIS_CONFIG?.provider || r.provider || "") + (paused ? " · PAUSED" : "");
    $("#pauseBtn").classList.toggle("paused", paused);
    $("#pauseBtn").textContent = paused ? "▶ Resume Actions" : "⏸ Pause All Actions";
  } catch { $("#statusDot").classList.remove("on"); }
}
/* inspector */
async function loadInspector() {
  const w = await api("/api/workflows"); const p = await api("/api/policy");
  $("#wfList").innerHTML = "";
  (w.workflows || []).forEach(f => {
    const b = document.createElement("button"); b.textContent = f.title; b.style.margin = "0 6px 6px 0"; b.title = f.description;
    b.onclick = () => runWorkflow(f.id, f.id === "workspace_cleanup"); $("#wfList").appendChild(b);
  });
  $("#policyView").textContent = JSON.stringify(p, null, 1); refreshAudit();
}
/* command palette */
const COMMANDS = [
  {label: "⚡ Focus Mode workflow", run: () => runWorkflow("focus_mode", false)},
  {label: "🧹 Cleanup Downloads — dry-run preview", run: () => runWorkflow("workspace_cleanup", true)},
  {label: "🩺 System diagnostics", run: () => runWorkflow("system_diagnostics", false)},
  {label: "📸 Screenshot", run: () => send("screenshot")},
  {label: "🪟 List windows", run: () => send("list windows")},
  {label: "⏸ Toggle pause (kill-switch)", run: () => togglePause()},
  {label: "🧾 Toggle inspector", run: () => toggleInspector()},
  {label: "🧹 Clear feed", run: () => $("#feed").innerHTML = ""},
  {label: "💬 Focus input", run: () => $("#msg").focus()},
];
let palSel = 0;
function openPalette() { $("#palette").classList.remove("hidden"); $("#paletteInput").value = ""; renderPalette(""); $("#paletteInput").focus(); }
function closePalette() { $("#palette").classList.add("hidden"); }
function renderPalette(q) {
  const items = COMMANDS.filter(c => c.label.toLowerCase().includes(q.toLowerCase()));
  palSel = Math.min(palSel, Math.max(0, items.length - 1));
  $("#paletteList").innerHTML = "";
  items.forEach((c, i) => { const d = document.createElement("div"); d.textContent = c.label; d.className = i === palSel ? "sel" : "";
    d.onclick = () => { closePalette(); c.run(); }; $("#paletteList").appendChild(d); });
  $("#paletteList").dataset.items = JSON.stringify(items.map(c => c.label));
}
function togglePause() { api("/api/pause", {method: "POST", body: JSON.stringify({paused: !paused})}).then(health); }
function toggleInspector() { const el = $("#inspector"); el.classList.toggle("hidden"); if (!el.classList.contains("hidden")) loadInspector(); }

/* wiring */
$("#sendBtn").onclick = () => send($("#msg").value);
$("#msg").addEventListener("keydown", e => { if (e.key === "Enter") send($("#msg").value); });
$("#pauseBtn").onclick = togglePause;
$("#abortBtn").onclick = async () => { await api("/api/abort", {method: "POST", body: "{}"}); addMsg("JARVIS", "Abort sent — running task stopped at next step."); };
$("#inspectorBtn").onclick = toggleInspector;
$("#settingsBtn").onclick = () => { const t = prompt("Daemon token:", token); if (t) { token = t; localStorage.setItem("jarvisToken", t); health(); } };
$("#modeSel").addEventListener("click", e => { if (e.target.dataset.mode) { mode = e.target.dataset.mode;
  document.querySelectorAll("#modeSel button").forEach(b => b.classList.toggle("active", b.dataset.mode === mode)); } });
document.querySelectorAll("#chips .chip").forEach(c => c.onclick = () =>
  c.dataset.wf ? runWorkflow(c.dataset.wf, c.dataset.wf === "workspace_cleanup") : send(c.dataset.cmd));
$("#attachInput").onchange = async e => { const f = e.target.files[0]; if (!f) return;
  attachment = {name: f.name, text: (await f.text()).slice(0, 20000)}; $("#attachChip").textContent = "📎 " + f.name; };
$("#micBtn").onclick = () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return addMsg("JARVIS", "Speech recognition isn't available in this browser — type instead. (Daemon voice loop is pluggable; see README.)");
  const r = new SR(); r.lang = "en-US"; r.onresult = ev => { $("#msg").value = ev.results[0][0].transcript; send($("#msg").value); };
  r.start();
};
$("#paletteInput").addEventListener("input", e => { palSel = 0; renderPalette(e.target.value); });
document.addEventListener("keydown", e => {
  if ((e.ctrlKey && e.key.toLowerCase() === "k") || (e.altKey && e.key === " ")) { e.preventDefault(); $("#palette").classList.contains("hidden") ? openPalette() : closePalette(); }
  else if (e.key === "Escape") closePalette();
  else if (!$("#palette").classList.contains("hidden") && e.key === "ArrowDown") { e.preventDefault(); palSel++; renderPalette($("#paletteInput").value); }
  else if (!$("#palette").classList.contains("hidden") && e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(0, palSel - 1); renderPalette($("#paletteInput").value); }
  else if (!$("#palette").classList.contains("hidden") && e.key === "Enter") {
    const labels = JSON.parse($("#paletteList").dataset.items || "[]");
    const cmd = COMMANDS.find(c => c.label === labels[palSel]); closePalette(); cmd?.run();
  }
});
addMsg("JARVIS", "At your service. Press Ctrl+K for commands. Try “open notepad”, “diagnostics”, or a chip below.");
health(); setInterval(health, 5000);
