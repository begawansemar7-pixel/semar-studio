"use strict";
// Story Factory: story -> storyboard (Claude) -> pictures and clips (Replicate) -> film.
// Uses the helpers from app.js: $, api, esc, media, toast, busy, voices.

const F = {
  project: null,   // the open project, as the server returned it
  saveTimer: null,
  pollTimer: null,
  dirty: false,
};
const JOB_LABEL = { storyboard: "Storyboard", assets: "Cast and locations", images: "Shot pictures", videos: "Shot clips", film: "Film", all: "Full production" };

// ---------- tabs ----------
function showTab(name) {
  const factory = name === "factory";
  $("makerView").hidden = factory;
  $("factoryView").hidden = !factory;
  $("tabMaker").setAttribute("aria-selected", String(!factory));
  $("tabFactory").setAttribute("aria-selected", String(factory));
  localStorage.setItem("semar.tab", name);
  if (factory) loadProjects();
}

// ---------- project list ----------
async function loadProjects() {
  let list;
  try { list = await api("/api/factory/projects"); } catch (_) { return; }
  $("fList").innerHTML = list.map((p) => {
    const running = p.job && p.job.status === "running";
    const state = running ? `${JOB_LABEL[p.job.kind]} · ${p.job.progress}%` : p.film ? "Film ready" : `${p.shots} shots`;
    return `<button type="button" class="f-item ${F.project && F.project.id === p.id ? "active" : ""}" data-id="${p.id}">
      ${p.thumb_url ? `<img src="${esc(media(p.thumb_url))}" alt="" loading="lazy">` : `<span class="f-thumb"></span>`}
      <span><strong>${esc(p.title)}</strong><small class="muted">${esc(state)}</small></span>
    </button>`;
  }).join("") || `<p class="muted small">No stories yet.</p>`;
}

async function openProject(id) {
  await flushSave();
  try { F.project = await api(`/api/factory/projects/${id}`); } catch (e) { localStorage.removeItem("semar.factory.open"); return toast(e.message, true); }
  localStorage.setItem("semar.factory.open", id);
  render();
  loadProjects();
  poll();
}

// ---------- helpers ----------
const running = () => F.project && F.project.job && F.project.job.status === "running";
const voiceOptions = (selected) => {
  const loc = F.project.locale || "id";
  const list = (typeof voices !== "undefined" && voices.length ? voices : []).filter((v) => v.locale.split("-")[0] === loc || v.name === selected);
  const opts = list.length ? list : [{ name: selected || "id-ID-GadisNeural", gender: "", locale: "" }];
  return opts.map((v) => `<option value="${esc(v.name)}" ${v.name === selected ? "selected" : ""}>${esc(v.name.replace(/Neural$/, ""))}${v.gender ? " · " + esc(v.gender) : ""}</option>`).join("");
};
const optionList = (items, selected, empty) =>
  (empty !== undefined ? `<option value="">${esc(empty)}</option>` : "") +
  items.map((i) => `<option value="${esc(i.id)}" ${i.id === selected ? "selected" : ""}>${esc(i.name || i.id)}</option>`).join("");

function picture(item, alt) {
  if (item.video_url) return `<video src="${esc(media(item.video_url))}" poster="${esc(media(item.image_url))}" controls muted loop preload="none" playsinline></video>`;
  if (item.image_url) return `<img src="${esc(media(item.image_url))}" alt="${esc(alt)}" loading="lazy">`;
  return `<div class="f-placeholder">${esc(alt)}</div>`;
}

// ---------- render ----------
function render() {
  const p = F.project;
  if (!p) return;
  const lock = running() ? "disabled" : "";
  const langOptions = $("language").innerHTML;
  const shots = p.shots.map((s, i) => shotRow(s, i, p)).join("");
  const job = p.job;
  $("fMain").dataset.aspect = p.aspect;
  $("fMain").innerHTML = `
  <div class="f-head">
    <input id="fTitle" class="f-title" type="text" value="${esc(p.title)}" maxlength="120" aria-label="Story title" ${lock}>
    <button type="button" class="btn small ghost danger" id="fDelete" ${lock}>Delete story</button>
  </div>
  ${p.logline ? `<p class="muted f-logline">${esc(p.logline)}</p>` : ""}
  ${job ? `<div class="f-job ${job.status}" role="status">
      <div class="label-row"><strong>${esc(JOB_LABEL[job.kind] || job.kind)}: ${job.status === "running" ? esc(job.step) : job.status === "done" ? "finished" : "failed"}</strong>
      ${job.status === "running" ? `<span class="muted">${job.progress}%</span>` : ""}</div>
      ${job.status === "running" ? `<div class="progress"><div style="width:${job.progress}%"></div></div>` : ""}
      ${job.error ? `<p class="task-error">${esc(job.error)}</p>` : ""}
    </div>` : ""}

  <fieldset class="f-body" ${lock}>
  <section class="card">
    <h2><span class="num">1</span> Story</h2>
    <textarea id="fStory" rows="8" maxlength="30000" placeholder="Paste or write your story, a synopsis, or a script.">${esc(p.story)}</textarea>
    <div class="row f-four">
      <label class="field"><span>Language</span><select id="fLanguage">${langOptions}</select></label>
      <label class="field"><span>Frame</span><select id="fAspect">
        <option value="9:16">9:16 Portrait</option><option value="16:9">16:9 Landscape</option><option value="1:1">1:1 Square</option></select></label>
      <label class="field"><span>Shots</span><input id="fShotsTarget" type="number" min="3" max="40" value="${p.shots_target}"></label>
      <label class="field"><span>Visual style</span><input id="fStyle" type="text" maxlength="500" value="${esc(p.style)}" placeholder="e.g. 3D anime, Ghibli watercolor, live-action"></label>
    </div>
    <div class="f-actions">
      <span class="muted small">${p.shots.length ? "Creating it again replaces the cast, locations and shots below." : "Claude writes the cast, locations and shot list."}</span>
      <button type="button" class="btn primary" data-job="storyboard">${p.shots.length ? "Create storyboard again" : "Create storyboard"}</button>
    </div>
  </section>

  ${p.shots.length ? `
  <section class="card">
    <h2><span class="num">2</span> Cast and locations
      <button type="button" class="btn small f-right" data-job="assets">Draw missing</button></h2>
    <label class="field"><span>Style prompt used in every picture</span>
      <textarea id="fStylePrompt" rows="2" maxlength="2000">${esc(p.style_prompt)}</textarea></label>
    <div class="f-assets">
      ${p.characters.map((c) => `
      <div class="f-asset" data-kind="character" data-id="${esc(c.id)}">
        ${picture(c, c.name)}
        <input class="a-name" type="text" value="${esc(c.name)}" maxlength="80" aria-label="Character name">
        <textarea class="a-desc" rows="4" maxlength="2000" aria-label="Look of ${esc(c.name)}">${esc(c.description)}</textarea>
        <select class="a-voice" aria-label="Voice of ${esc(c.name)}">${voiceOptions(c.voice)}</select>
        <input class="a-gender" type="hidden" value="${esc(c.gender)}">
        ${c.error ? `<p class="task-error">${esc(c.error)}</p>` : ""}
        <button type="button" class="btn small" data-job="assets" data-ids="${esc(c.id)}">${c.image ? "Redraw" : "Draw"}</button>
      </div>`).join("")}
      ${p.locations.map((l) => `
      <div class="f-asset" data-kind="location" data-id="${esc(l.id)}">
        ${picture(l, l.name)}
        <input class="a-name" type="text" value="${esc(l.name)}" maxlength="80" aria-label="Location name">
        <textarea class="a-desc" rows="4" maxlength="2000" aria-label="Look of ${esc(l.name)}">${esc(l.description)}</textarea>
        <span class="muted small">Location</span>
        ${l.error ? `<p class="task-error">${esc(l.error)}</p>` : ""}
        <button type="button" class="btn small" data-job="assets" data-ids="${esc(l.id)}">${l.image ? "Redraw" : "Draw"}</button>
      </div>`).join("")}
    </div>
    <p class="muted small">A character's picture becomes the reference for that character in every shot, which keeps their face and clothes the same.</p>
  </section>

  <section class="card">
    <h2><span class="num">3</span> Storyboard <span class="muted small">${p.shots.length} shots</span>
      <span class="f-right f-btns">
        <button type="button" class="btn small" data-job="images">Draw missing</button>
        <button type="button" class="btn small" data-job="videos">Animate missing</button>
      </span></h2>
    <div id="fShots" class="f-shots">${shots}</div>
    <button type="button" class="btn small ghost" id="fAddShot">Add shot</button>
  </section>

  <section class="card">
    <h2><span class="num">4</span> Film</h2>
    <div class="row three">
      <label class="field"><span>Narrator voice</span><select id="fNarrator">${voiceOptions(p.narrator_voice)}</select></label>
      <label class="field"><span>Background music</span><select id="fBgm">${$("bgm").innerHTML}</select></label>
      <label class="field"><span>Music volume <output id="fBgmOut">${Math.round(p.bgm_volume * 100)}%</output></span>
        <input type="range" id="fBgmVolume" min="0" max="0.6" step="0.02" value="${p.bgm_volume}"></label>
    </div>
    <label class="check"><input type="checkbox" id="fSubtitles" ${p.subtitles ? "checked" : ""}> Show dialogue as subtitles</label>
    <div class="f-actions">
      <span class="muted small">Shots without a clip use their picture with a slow zoom.</span>
      <button type="button" class="btn" data-job="all">Produce everything missing</button>
      <button type="button" class="btn primary" data-job="film">Assemble film</button>
    </div>
    ${p.film && p.film.video_url ? `<div class="f-film">
      <video controls preload="metadata" poster="${esc(media(p.film.thumb_url))}" src="${esc(media(p.film.video_url))}"></video>
      <div class="task-actions"><a href="${esc(media(p.film.video_url))}" download>Download film (${p.film.duration} s)</a>
      ${p.film.srt_url ? `<a href="${esc(media(p.film.srt_url))}" download>Subtitles (.srt)</a>` : ""}</div>
    </div>` : ""}
  </section>` : ""}
  </fieldset>`;

  $("fLanguage").value = p.language;
  $("fAspect").value = p.aspect;
  if ($("fBgm")) {
    $("fBgm").value = [...$("fBgm").options].some((o) => o.value === p.bgm) ? p.bgm : "";
  }
}

function shotRow(s, i, p) {
  const cast = p.characters.map((c) => `<label class="chip"><input type="checkbox" value="${esc(c.id)}" ${s.character_ids.includes(c.id) ? "checked" : ""}>${esc(c.name)}</label>`).join("");
  return `<article class="f-shot" data-id="${esc(s.id)}">
    <div class="f-shot-media">${picture(s, `Shot ${i + 1}`)}</div>
    <div class="f-shot-body">
      <div class="f-shot-top">
        <strong>Shot ${i + 1}</strong>
        <label class="mini">Scene <input class="s-scene" type="number" min="1" max="999" value="${s.scene}"></label>
        <input class="s-type" type="text" value="${esc(s.shot_type)}" maxlength="120" placeholder="Framing" aria-label="Framing">
        <select class="s-loc" aria-label="Location">${optionList(p.locations, s.location_id, "No location")}</select>
        <span class="f-right f-btns">
          <button type="button" class="icon" data-move="-1" aria-label="Move shot ${i + 1} up" ${i === 0 ? "disabled" : ""}>↑</button>
          <button type="button" class="icon" data-move="1" aria-label="Move shot ${i + 1} down" ${i === p.shots.length - 1 ? "disabled" : ""}>↓</button>
          <button type="button" class="icon danger" data-remove aria-label="Remove shot ${i + 1}">×</button>
        </span>
      </div>
      <textarea class="s-action" rows="2" maxlength="2000" placeholder="What the frame shows" aria-label="What shot ${i + 1} shows">${esc(s.action)}</textarea>
      <input class="s-motion" type="text" maxlength="1000" value="${esc(s.motion)}" placeholder="Movement and camera" aria-label="Movement in shot ${i + 1}">
      <div class="f-dialogue">
        <select class="s-speaker" aria-label="Speaker">${optionList([{ id: "narrator", name: "Narrator" }, ...p.characters], s.speaker, "Nobody speaks")}</select>
        <input class="s-dialogue" type="text" maxlength="1000" value="${esc(s.dialogue)}" placeholder="Spoken line" aria-label="Spoken line in shot ${i + 1}">
      </div>
      <div class="f-cast">${cast}</div>
      ${s.error ? `<p class="task-error">${esc(s.error)}</p>` : ""}
      <div class="f-btns">
        <button type="button" class="btn small" data-job="images" data-ids="${esc(s.id)}">${s.image ? "Redraw" : "Draw"}</button>
        <button type="button" class="btn small" data-job="videos" data-ids="${esc(s.id)}" ${s.image ? "" : "disabled title=\"Draw the picture first\""}>${s.video ? "Animate again" : "Animate"}</button>
      </div>
    </div>
  </article>`;
}

// ---------- collect edits ----------
function collect() {
  const p = F.project;
  const val = (id) => ($(id) ? $(id).value : undefined);
  const edit = {
    title: val("fTitle"), story: val("fStory"), style: val("fStyle"), language: val("fLanguage"),
    locale: $("fLanguage").selectedOptions[0]?.dataset.locale || p.locale,
    aspect: val("fAspect"), shots_target: Math.min(40, Math.max(3, Number(val("fShotsTarget")) || 12)),
  };
  if (!p.shots.length) return edit;
  edit.style_prompt = val("fStylePrompt");
  edit.narrator_voice = val("fNarrator");
  edit.bgm = val("fBgm");
  edit.bgm_volume = Number(val("fBgmVolume"));
  edit.subtitles = $("fSubtitles").checked;
  const assets = [...document.querySelectorAll(".f-asset")];
  edit.characters = assets.filter((a) => a.dataset.kind === "character").map((a) => ({
    id: a.dataset.id, name: a.querySelector(".a-name").value, description: a.querySelector(".a-desc").value,
    voice: a.querySelector(".a-voice").value, gender: a.querySelector(".a-gender").value || "unknown",
  }));
  edit.locations = assets.filter((a) => a.dataset.kind === "location").map((a) => ({
    id: a.dataset.id, name: a.querySelector(".a-name").value, description: a.querySelector(".a-desc").value,
  }));
  edit.shots = [...document.querySelectorAll(".f-shot")].map((el) => {
    const old = p.shots.find((s) => s.id === el.dataset.id) || {};
    return {
      id: el.dataset.id.startsWith("new") ? "" : el.dataset.id,
      scene: Number(el.querySelector(".s-scene").value) || 1,
      shot_type: el.querySelector(".s-type").value, location_id: el.querySelector(".s-loc").value,
      action: el.querySelector(".s-action").value, motion: el.querySelector(".s-motion").value,
      speaker: el.querySelector(".s-speaker").value, dialogue: el.querySelector(".s-dialogue").value,
      character_ids: [...el.querySelectorAll(".f-cast input:checked")].map((c) => c.value),
      duration: old.duration || 5,
    };
  });
  return edit;
}

function scheduleSave() {
  F.dirty = true;
  clearTimeout(F.saveTimer);
  F.saveTimer = setTimeout(save, 900);
}

async function save({ rerender = false } = {}) {
  clearTimeout(F.saveTimer);
  if (!F.project || !F.dirty || running()) return;
  F.dirty = false;
  try {
    F.project = await api(`/api/factory/projects/${F.project.id}`, { method: "PATCH", json: collect() });
    if (rerender) render();
    loadProjects();
  } catch (e) { F.dirty = true; toast(e.message, true); }
}
const flushSave = () => save();

// ---------- jobs ----------
async function startJob(kind, ids = []) {
  if (kind === "storyboard" && F.project.shots.length &&
      !confirm("Create the storyboard again? This replaces the cast, locations, shots and their pictures.")) return;
  F.dirty = true;
  await save();
  try {
    F.project = await api(`/api/factory/projects/${F.project.id}/jobs`, { json: { kind, ids } });
    render();
    loadProjects();
    poll();
  } catch (e) { toast(e.message, true); }
}

function poll() {
  clearTimeout(F.pollTimer);
  if (!running()) return;
  F.pollTimer = setTimeout(async () => {
    if (!F.project) return;
    try {
      const fresh = await api(`/api/factory/projects/${F.project.id}`);
      if (F.project && fresh.id === F.project.id) {
        const changed = JSON.stringify(fresh.job) !== JSON.stringify(F.project.job) ||
          fresh.shots.map((s) => s.image + s.video).join() !== F.project.shots.map((s) => s.image + s.video).join();
        F.project = fresh;
        if (changed) { render(); loadProjects(); }
        if (!running() && fresh.job && fresh.job.status !== "running") {
          toast(fresh.job.status === "failed" ? `${JOB_LABEL[fresh.job.kind]} failed` : `${JOB_LABEL[fresh.job.kind]} finished`, fresh.job.status === "failed");
        }
      }
    } catch (_) { /* keep polling */ }
    poll();
  }, 2000);
}

// ---------- wire up ----------
document.addEventListener("DOMContentLoaded", () => {
  $("tabMaker").addEventListener("click", () => showTab("maker"));
  $("tabFactory").addEventListener("click", () => showTab("factory"));

  $("fNew").addEventListener("click", async (e) => busy(e.target, "Creating…", async () => {
    await flushSave();
    try {
      const lang = $("language");
      const p = await api("/api/factory/projects", { json: { title: "New story", language: lang.value, locale: lang.selectedOptions[0].dataset.locale } });
      await openProject(p.id);
      $("fStory")?.focus();
    } catch (err) { toast(err.message, true); }
  }));

  $("fList").addEventListener("click", (e) => {
    const item = e.target.closest(".f-item");
    if (item) openProject(item.dataset.id);
  });

  const main = $("fMain");
  main.addEventListener("input", (e) => {
    if (e.target.id === "fBgmVolume") $("fBgmOut").textContent = Math.round(e.target.value * 100) + "%";
    scheduleSave();
  });
  main.addEventListener("change", scheduleSave);
  main.addEventListener("click", async (e) => {
    const job = e.target.closest("[data-job]");
    if (job) return startJob(job.dataset.job, job.dataset.ids ? [job.dataset.ids] : []);
    const shot = e.target.closest(".f-shot");
    if (e.target.closest("[data-move]") && shot) {
      const dir = Number(e.target.closest("[data-move]").dataset.move);
      const sib = dir < 0 ? shot.previousElementSibling : shot.nextElementSibling;
      if (sib) { dir < 0 ? sib.before(shot) : sib.after(shot); F.dirty = true; await save({ rerender: true }); }
      return;
    }
    if (e.target.closest("[data-remove]") && shot) {
      if (!confirm("Remove this shot?")) return;
      shot.remove(); F.dirty = true; await save({ rerender: true });
      return;
    }
    if (e.target.id === "fAddShot") {
      const p = F.project;
      const last = p.shots[p.shots.length - 1] || {};
      const tmp = document.createElement("div");
      tmp.innerHTML = shotRow({ id: "new" + Date.now(), scene: last.scene || 1, location_id: last.location_id || "", character_ids: [],
        shot_type: "medium shot", action: "", motion: "", dialogue: "", speaker: "", duration: 5 }, p.shots.length, p);
      $("fShots").append(tmp.firstElementChild);
      F.dirty = true; await save({ rerender: true });
      return;
    }
    if (e.target.id === "fDelete") {
      if (!confirm(`Delete "${F.project.title}" and all its pictures and clips?`)) return;
      try {
        await api(`/api/factory/projects/${F.project.id}`, { method: "DELETE" });
        F.project = null; localStorage.removeItem("semar.factory.open");
        $("fMain").innerHTML = `<div class="empty f-empty"><p><strong>Story deleted.</strong></p><p>Pick another story or press New story.</p></div>`;
        loadProjects();
      } catch (err) { toast(err.message, true); }
    }
  });
  window.addEventListener("beforeunload", () => { if (F.dirty) save(); });
});

document.addEventListener("semar:ready", () => {
  if (localStorage.getItem("semar.tab") === "factory") {
    showTab("factory");
    const open = localStorage.getItem("semar.factory.open");
    if (open) openProject(open).catch(() => localStorage.removeItem("semar.factory.open"));
  }
});
