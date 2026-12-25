"use strict";

const $ = (id) => document.getElementById(id);
const FORM_KEY = "semar.form.v1";
const SERVER_KEY = "semar.server";
const TOKEN_KEY = "semar.token";
// Where the backend lives. Empty = same site as this page (the Docker app).
// A hosted copy of this page (Cloudflare Pages) points at the tunnel URL.
const serverBase = () => (localStorage.getItem(SERVER_KEY) || window.SEMAR_DEFAULT_SERVER || "").replace(/\/+$/, "");
const token = () => localStorage.getItem(TOKEN_KEY) || "";
const media = (u) => (u && u.startsWith("/") ? serverBase() + u : u || "");
let voices = [];
let selectedMaterials = [];
let pollTimer = null;

// ---------- helpers ----------
class AuthError extends Error {}

async function api(path, opts = {}) {
  const init = { ...opts, headers: {} };
  delete init.json;
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(opts.json);
  }
  if (token()) init.headers.authorization = `Bearer ${token()}`;
  let res;
  try {
    res = await fetch(serverBase() + path, init);
  } catch (_) {
    throw new Error(`Can't reach the SEMAR server${serverBase() ? " at " + serverBase() : ""}. Is it running?`);
  }
  if (res.status === 401) {
    showLogin("Enter the password for this server.");
    throw new AuthError("Password required");
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch (_) { /* not JSON */ }
    throw new Error(msg);
  }
  const type = res.headers.get("content-type") || "";
  return type.includes("json") ? res.json() : res;
}

function toast(msg, isError = false) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast" + (isError ? " err" : "");
  el.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (el.hidden = true), isError ? 6000 : 3000);
}

async function busy(btn, label, fn) {
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = label;
  try { return await fn(); } finally { btn.disabled = false; btn.textContent = old; }
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const source = () => document.querySelector('input[name="source"]:checked').value;

// ---------- form state ----------
const persisted = ["subject", "language", "paragraphs", "aspect", "clipDuration", "concatMode", "videoCount",
  "voiceRate", "voiceVolume", "bgmVolume", "position", "fontSize", "color", "strokeColor"];

function saveForm() {
  const data = { source: source(), voice: $("voice").value, bgm: $("bgm").value, font: $("font").value,
    subtitles: $("subtitles").checked, background: $("background").checked, allVoices: $("allVoices").checked };
  persisted.forEach((id) => (data[id] = $(id).value));
  localStorage.setItem(FORM_KEY, JSON.stringify(data));
}

function restoreForm() {
  let data;
  try { data = JSON.parse(localStorage.getItem(FORM_KEY) || "{}"); } catch (_) { data = {}; }
  persisted.forEach((id) => { if (data[id] !== undefined) $(id).value = data[id]; });
  if (data.source) document.querySelector(`input[name="source"][value="${data.source}"]`).checked = true;
  $("subtitles").checked = data.subtitles ?? true;
  $("background").checked = !!data.background;
  $("allVoices").checked = !!data.allVoices;
  return data;
}

function syncOutputs() {
  $("rateOut").textContent = Number($("voiceRate").value).toFixed(2).replace(/0$/, "") + "×";
  $("volOut").textContent = Math.round($("voiceVolume").value * 100) + "%";
  $("bgmOut").textContent = Math.round($("bgmVolume").value * 100) + "%";
  $("sizeOut").textContent = $("fontSize").value;
  $("localPanel").hidden = source() !== "local";
  $("subPanel").hidden = !$("subtitles").checked;
  const prev = $("subPreview").firstElementChild;
  prev.style.color = $("color").value;
  prev.style.fontSize = Math.round($("fontSize").value / 2.6) + "px";
  prev.style.background = $("background").checked ? "rgba(0,0,0,.6)" : "transparent";
  const s = $("strokeColor").value;
  prev.style.textShadow = $("background").checked ? "none"
    : `-1px -1px 0 ${s}, 1px -1px 0 ${s}, -1px 1px 0 ${s}, 1px 1px 0 ${s}`;
  $("subPreview").style.placeItems = { top: "start center", center: "center", bottom: "end center" }[$("position").value];
  $("subPreview").style.padding = "10px";
}

// ---------- voices ----------
function renderVoices(preferred) {
  const loc = $("language").selectedOptions[0].dataset.locale;
  const all = $("allVoices").checked;
  const list = all ? voices : voices.filter((v) => v.locale.split("-")[0] === loc);
  const shown = list.length ? list : voices;
  const current = preferred || $("voice").value;
  $("voice").innerHTML = shown.map((v) => {
    const label = `${v.name.replace(/^[a-z]{2,3}-[A-Z]{2,}-/, "").replace(/Neural$/, "")} · ${v.gender} · ${v.locale}`;
    return `<option value="${esc(v.name)}">${esc(label)}</option>`;
  }).join("");
  if (shown.some((v) => v.name === current)) $("voice").value = current;
}

async function loadVoices(preferred) {
  try {
    voices = await api("/api/voices");
    renderVoices(preferred);
  } catch (e) {
    voices = [{ name: "id-ID-GadisNeural", gender: "Female", locale: "id-ID" }, { name: "id-ID-ArdiNeural", gender: "Male", locale: "id-ID" },
      { name: "en-US-AriaNeural", gender: "Female", locale: "en-US" }, { name: "en-US-GuyNeural", gender: "Male", locale: "en-US" }];
    renderVoices(preferred);
    toast("Could not load the full voice list (no internet?). Showing a few defaults.", true);
  }
}

// ---------- music & fonts ----------
async function loadBgm(preferred) {
  const files = await api("/api/bgm");
  const opts = [`<option value="">No music</option>`];
  if (files.length) opts.push(`<option value="random">Random from library</option>`);
  files.forEach((f) => opts.push(`<option value="${esc(f)}">${esc(f.replace(/^[0-9a-f]{8}_/, ""))}</option>`));
  $("bgm").innerHTML = opts.join("");
  const want = preferred ?? (files.length ? "random" : "");
  $("bgm").value = [...$("bgm").options].some((o) => o.value === want) ? want : "";
}

async function loadFonts(preferred) {
  const fonts = await api("/api/fonts");
  $("font").innerHTML = `<option value="">Default</option>` + fonts.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("");
  if (preferred && fonts.includes(preferred)) $("font").value = preferred;
}

// ---------- local materials ----------
async function loadMaterials() {
  const items = await api("/api/materials");
  selectedMaterials = selectedMaterials.filter((n) => items.some((i) => i.name === n));
  $("materials").innerHTML = items.map((m) => {
    const idx = selectedMaterials.indexOf(m.name);
    const media = m.type === "image"
      ? `<img src="${esc(media(m.url))}" alt="" loading="lazy">`
      : `<video src="${esc(media(m.url))}#t=0.5" muted preload="metadata"></video>`;
    return `<div class="mat ${idx >= 0 ? "selected" : ""}" data-name="${esc(m.name)}" title="${esc(m.name)}" tabindex="0" role="checkbox" aria-checked="${idx >= 0}">
      ${media}${idx >= 0 ? `<span class="order">${idx + 1}</span>` : ""}
      <button type="button" class="del" aria-label="Delete ${esc(m.name)}">×</button></div>`;
  }).join("") || `<p class="muted">No files uploaded yet.</p>`;
}

async function uploadMaterials(files) {
  if (!files.length) return;
  const fd = new FormData();
  [...files].forEach((f) => fd.append("files", f));
  toast(`Uploading ${files.length} file(s)…`);
  try {
    const saved = await api("/api/materials", { method: "POST", body: fd });
    saved.forEach((s) => selectedMaterials.push(s.name));
    await loadMaterials();
    toast("Upload complete");
  } catch (e) { toast(e.message, true); }
}

// ---------- tasks ----------
function taskCard(t) {
  const title = t.params.subject || (t.script || "").slice(0, 70) || "Untitled";
  const label = { queued: "Queued", running: "Working", done: "Ready", failed: "Failed" }[t.status];
  const outputs = (t.outputs || []).map((o, i) => `
    <div>
      <video controls preload="none" poster="${esc(media(o.thumb))}" src="${esc(media(o.video))}"></video>
      <div class="task-actions"><a href="${esc(media(o.video))}" download>Download${t.outputs.length > 1 ? " " + (i + 1) : ""}</a></div>
    </div>`).join("");
  const showBar = t.status === "running" || t.status === "queued";
  return `<article class="task" data-id="${t.id}">
    <div class="task-head">
      <div class="task-title">${esc(title)}</div>
      <span class="badge ${t.status}">${label}</span>
    </div>
    ${showBar ? `<div class="progress" role="progressbar" aria-valuenow="${t.progress}" aria-valuemin="0" aria-valuemax="100"><div style="width:${t.progress}%"></div></div>
      <div class="muted">${esc(t.step)} · ${t.progress}%</div>` : ""}
    ${t.status === "failed" ? `<p class="task-error">${esc(t.error)}</p>` : ""}
    ${outputs ? `<div class="outputs">${outputs}</div>` : ""}
    ${t.script ? `<details class="script"><summary>Script${t.terms?.length ? " and keywords" : ""}</summary><p>${esc(t.script)}</p>
      ${t.terms?.length ? `<p class="muted">Keywords: ${esc(t.terms.join(", "))}</p>` : ""}</details>` : ""}
    <div class="task-actions">
      ${t.srt && t.status === "done" ? `<a href="${esc(media(t.srt))}" download>Subtitles (.srt)</a><a href="${esc(media(t.audio))}" download>Voice (.mp3)</a>` : ""}
      <span class="spacer"></span>
      <button type="button" class="btn small ghost" data-act="reuse">Reuse settings</button>
      ${showBar ? "" : `<button type="button" class="btn small ghost danger" data-act="delete">Delete</button>`}
    </div>
  </article>`;
}

let lastTasks = [];
async function refreshTasks() {
  let list;
  try { list = await api("/api/tasks"); } catch (_) { return; }
  lastTasks = list;
  const box = $("tasks");
  // Keep playing videos alive: only re-render cards whose state changed.
  const sig = (t) => `${t.status}|${t.progress}|${t.step}|${(t.outputs || []).length}|${(t.outputs || []).map((o) => o.video.split("?")[0]).join()}`;
  if (!list.length) {
    box.innerHTML = `<div class="empty"><p><strong>No videos yet.</strong></p><p>Fill in a subject, press Generate, and your video shows up here.</p></div>`;
  } else {
    const existing = new Map([...box.querySelectorAll(".task")].map((el) => [el.dataset.id, el]));
    box.querySelector(".empty")?.remove();
    list.forEach((t, i) => {
      let el = existing.get(t.id);
      if (!el || el.dataset.sig !== sig(t)) {
        const tmp = document.createElement("div");
        tmp.innerHTML = taskCard(t).trim();
        const fresh = tmp.firstElementChild;
        fresh.dataset.sig = sig(t);
        if (el) el.replaceWith(fresh); else box.insertBefore(fresh, box.children[i] || null);
        el = fresh;
      }
      existing.delete(t.id);
    });
    existing.forEach((el) => el.remove());
  }
  $("taskCount").textContent = list.length ? `${list.length} total` : "";
  const active = list.some((t) => t.status === "running" || t.status === "queued");
  clearTimeout(pollTimer);
  if (active) pollTimer = setTimeout(refreshTasks, 1500);
}

function collectParams() {
  return {
    subject: $("subject").value.trim(),
    script: $("script").value.trim(),
    language: $("language").value,
    paragraphs: Number($("paragraphs").value),
    terms: $("terms").value.split(",").map((s) => s.trim()).filter(Boolean),
    source: source(),
    local_materials: selectedMaterials,
    aspect: $("aspect").value,
    concat_mode: $("concatMode").value,
    clip_duration: Number($("clipDuration").value),
    video_count: Number($("videoCount").value),
    voice: $("voice").value,
    voice_rate: Number($("voiceRate").value),
    voice_volume: Number($("voiceVolume").value),
    bgm: $("bgm").value,
    bgm_volume: Number($("bgmVolume").value),
    subtitles: $("subtitles").checked,
    font: $("font").value,
    font_size: Number($("fontSize").value),
    color: $("color").value,
    stroke_color: $("strokeColor").value,
    position: $("position").value,
    background: $("background").checked,
  };
}

function applyParams(p) {
  $("subject").value = p.subject || "";
  $("script").value = p.script || "";
  $("terms").value = (p.terms || []).join(", ");
  const map = { language: "language", paragraphs: "paragraphs", aspect: "aspect", concat_mode: "concatMode",
    clip_duration: "clipDuration", video_count: "videoCount", voice_rate: "voiceRate", voice_volume: "voiceVolume",
    bgm_volume: "bgmVolume", font_size: "fontSize", color: "color", stroke_color: "strokeColor", position: "position" };
  Object.entries(map).forEach(([k, id]) => { if (p[k] !== undefined) $(id).value = String(p[k]); });
  document.querySelector(`input[name="source"][value="${p.source}"]`).checked = true;
  $("subtitles").checked = p.subtitles;
  $("background").checked = p.background;
  renderVoices(p.voice);
  if ([...$("bgm").options].some((o) => o.value === p.bgm)) $("bgm").value = p.bgm;
  selectedMaterials = [...(p.local_materials || [])];
  if (p.source === "local") loadMaterials();
  syncOutputs();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ---------- settings ----------
async function openSettings() {
  const c = await api("/api/config");
  $("cfgProvider").value = c.llm_provider;
  $("cfgBaseUrl").value = c.llm_base_url;
  $("cfgModel").value = c.llm_model;
  $("cfgKey").value = c.llm_api_key;
  $("cfgPexels").value = c.pexels_api_key;
  $("cfgPixabay").value = c.pixabay_api_key;
  $("cfgProxy").value = c.proxy;
  $("cfgAnthropic").value = c.anthropic_api_key;
  $("cfgFactoryModel").value = c.factory_model;
  $("cfgReplicate").value = c.replicate_api_token;
  $("cfgImageModel").value = c.replicate_image_model;
  $("cfgRefModel").value = c.replicate_ref_model;
  $("cfgVideoModel").value = c.replicate_video_model;
  $("baseUrlField").hidden = c.llm_provider !== "openai";
  $("settings").showModal();
}

async function checkSetup() {
  const [health, cfg] = await Promise.all([api("/api/health"), api("/api/config")]);
  const notes = [];
  if (!health.ffmpeg) notes.push("ffmpeg is not installed on the server, so videos can't be rendered yet. Install ffmpeg or set FFMPEG_PATH, then restart.");
  if (cfg.llm_provider !== "none" && !cfg.llm_api_key && cfg.llm_provider === "anthropic") notes.push("Add an Anthropic API key in Settings to let the AI write scripts.");
  if (cfg.llm_provider === "openai" && !cfg.llm_api_key && !/localhost|127\.0\.0\.1/.test(cfg.llm_base_url)) notes.push("Add an AI API key in Settings so the AI can write scripts, or write scripts yourself.");
  if (!cfg.pexels_api_key && !cfg.pixabay_api_key) notes.push("Add a free Pexels or Pixabay key in Settings for stock footage, or use your own files.");
  $("banner").hidden = !notes.length;
  $("banner").innerHTML = notes.map((n) => `<div>${esc(n)}</div>`).join("");
}

// ---------- login ----------
function showLogin(message = "") {
  if ($("login").open) { $("loginError").textContent = message; return; }
  $("loginServer").value = serverBase();
  $("loginPassword").value = "";
  $("loginError").textContent = message;
  $("login").showModal();
  $("loginPassword").focus();
}

async function connect() {
  // Returns true when the app can talk to the server with the saved credentials.
  let health;
  try {
    const res = await fetch(serverBase() + "/api/health");
    health = await res.json();
  } catch (_) {
    showLogin(serverBase() ? `Can't reach ${serverBase()}. Check the address and that the server is running.`
      : "Enter the address of your SEMAR server.");
    return false;
  }
  $("signOut").hidden = !health.auth;
  if (!health.auth) return true;
  if (!token()) { showLogin(); return false; }
  try { await api("/api/config"); return true; } catch (_) { return false; }
}

async function loadAll() {
  const saved = restoreForm();
  syncOutputs();
  await Promise.allSettled([loadVoices(saved.voice), loadBgm(saved.bgm), loadFonts(saved.font), refreshTasks(), checkSetup()]);
  document.dispatchEvent(new Event("semar:ready"));
  if (source() === "local") loadMaterials();
}

// ---------- wire up ----------
document.addEventListener("DOMContentLoaded", async () => {
  restoreForm();
  syncOutputs();

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const server = $("loginServer").value.trim().replace(/\/+$/, "");
    if (server && !/^https?:\/\//.test(server)) { $("loginError").textContent = "The address must start with https://"; return; }
    localStorage.setItem(SERVER_KEY, server);
    localStorage.setItem(TOKEN_KEY, $("loginPassword").value);
    await busy($("loginSubmit"), "Signing in…", async () => {
      $("login").close();
      if (await connect()) { toast("Connected"); loadAll(); }
    });
  });
  $("login").addEventListener("cancel", (e) => e.preventDefault()); // the app is useless until connected
  $("signOut").addEventListener("click", () => { localStorage.removeItem(TOKEN_KEY); location.reload(); });

  if (await connect()) await loadAll();

  $("form").addEventListener("input", () => { syncOutputs(); saveForm(); });
  $("form").addEventListener("change", (e) => {
    if (e.target.id === "language" || e.target.id === "allVoices") renderVoices();
    if (e.target.name === "source" && source() === "local") loadMaterials();
    syncOutputs(); saveForm();
  });

  $("genScript").addEventListener("click", (e) => busy(e.target, "Writing…", async () => {
    const subject = $("subject").value.trim();
    if (!subject) { $("subject").focus(); return toast("Type a video subject first.", true); }
    try {
      const r = await api("/api/script", { json: { subject, language: $("language").value, paragraphs: Number($("paragraphs").value) } });
      $("script").value = r.script;
    } catch (err) { toast(err.message, true); }
  }));

  $("genTerms").addEventListener("click", (e) => busy(e.target, "Thinking…", async () => {
    if (!$("subject").value.trim() && !$("script").value.trim()) return toast("Type a subject or script first.", true);
    try {
      const r = await api("/api/terms", { json: { subject: $("subject").value, script: $("script").value } });
      $("terms").value = r.terms.join(", ");
    } catch (err) { toast(err.message, true); }
  }));

  $("previewVoice").addEventListener("click", (e) => busy(e.target, "Loading…", async () => {
    const sample = $("script").value.trim().slice(0, 160) || {
      id: "Halo! Ini contoh suara untuk video kamu.", en: "Hi! This is how your video will sound.",
    }[$("language").selectedOptions[0].dataset.locale] || "Hello! This is a voice sample.";
    try {
      const res = await api("/api/voices/preview", { json: { text: sample, voice: $("voice").value, rate: Number($("voiceRate").value) } });
      const url = URL.createObjectURL(await res.blob());
      new Audio(url).play();
    } catch (err) { toast(err.message, true); }
  }));

  $("bgmInput").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    try { const r = await api("/api/bgm", { method: "POST", body: fd }); await loadBgm(r.name); saveForm(); toast("Music added"); }
    catch (err) { toast(err.message, true); }
    e.target.value = "";
  });

  $("materialInput").addEventListener("change", (e) => { uploadMaterials(e.target.files); e.target.value = ""; });
  const dz = $("dropzone");
  ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => uploadMaterials(e.dataTransfer.files));

  const toggleMat = (el) => {
    const name = el.dataset.name;
    const i = selectedMaterials.indexOf(name);
    if (i >= 0) selectedMaterials.splice(i, 1); else selectedMaterials.push(name);
    loadMaterials();
  };
  $("materials").addEventListener("click", async (e) => {
    const card = e.target.closest(".mat");
    if (!card) return;
    if (e.target.classList.contains("del")) {
      try { await api(`/api/materials/${encodeURIComponent(card.dataset.name)}`, { method: "DELETE" }); await loadMaterials(); }
      catch (err) { toast(err.message, true); }
      return;
    }
    toggleMat(card);
  });
  $("materials").addEventListener("keydown", (e) => {
    const card = e.target.closest(".mat");
    if (card && (e.key === " " || e.key === "Enter")) { e.preventDefault(); toggleMat(card); }
  });

  $("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("formError").textContent = "";
    const p = collectParams();
    if (!p.subject && !p.script) { $("formError").textContent = "Give a video subject or write a script."; $("subject").focus(); return; }
    if (p.source === "local" && !p.local_materials.length) { $("formError").textContent = "Upload and select at least one file for My files."; return; }
    await busy($("generate"), "Starting…", async () => {
      try { await api("/api/tasks", { json: p }); toast("Started. Your video appears on the right."); await refreshTasks(); }
      catch (err) { $("formError").textContent = err.message; }
    });
  });

  $("tasks").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const id = btn.closest(".task").dataset.id;
    const t = lastTasks.find((x) => x.id === id);
    if (btn.dataset.act === "reuse" && t) { applyParams({ ...t.params, script: t.script || t.params.script }); saveForm(); toast("Settings loaded into the form"); }
    if (btn.dataset.act === "delete") {
      if (!confirm("Delete this video and its files?")) return;
      try { await api(`/api/tasks/${id}`, { method: "DELETE" }); refreshTasks(); } catch (err) { toast(err.message, true); }
    }
  });

  $("openSettings").addEventListener("click", () => openSettings().catch((err) => toast(err.message, true)));
  $("cfgProvider").addEventListener("change", () => {
    const p = $("cfgProvider").value;
    $("baseUrlField").hidden = p !== "openai";
    if (p === "anthropic" && !$("cfgModel").value.startsWith("claude")) $("cfgModel").value = "claude-sonnet-5-5";
  });
  $("settings").addEventListener("close", async () => {
    if ($("settings").returnValue !== "save") return;
    try {
      await api("/api/config", { json: {
        llm_provider: $("cfgProvider").value, llm_base_url: $("cfgBaseUrl").value.trim(), llm_model: $("cfgModel").value.trim(),
        llm_api_key: $("cfgKey").value.trim(), pexels_api_key: $("cfgPexels").value.trim(),
        pixabay_api_key: $("cfgPixabay").value.trim(), proxy: $("cfgProxy").value.trim(),
        anthropic_api_key: $("cfgAnthropic").value.trim(), factory_model: $("cfgFactoryModel").value.trim() || "claude-opus-5-5",
        replicate_api_token: $("cfgReplicate").value.trim(), replicate_image_model: $("cfgImageModel").value.trim(),
        replicate_ref_model: $("cfgRefModel").value.trim(), replicate_video_model: $("cfgVideoModel").value.trim(),
      } });
      toast("Settings saved");
      checkSetup();
    } catch (err) { toast(err.message, true); }
  });
});
