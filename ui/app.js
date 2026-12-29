// Solo interfaz: todo lo que toca los cascos lo hace motor.py a traves de los comandos de la ventana.
const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);

const SOUNDS = {
  bateria: { name: "Batería baja", factory: "«Low Battery»", when: "Suena cuando queda poca batería.",
    icon: '<rect x="2" y="7" width="17" height="10" rx="2"/><path d="M22 11v2M6 10v4"/>' },
  encendido: { name: "Encendido", factory: "«Power on»", when: "Suena al encender los cascos.",
    icon: '<path d="M12 3v8M7 6.5a8 8 0 1 0 10 0"/>' },
  apagado: { name: "Apagado", factory: "«Power off»", when: "Suena al apagar los cascos.",
    icon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z"/>' },
};
const STEPS = ["Buscar el receptor", "Comprobar modelo y batería", "Leer la voz instalada", "Comprobar la copia de seguridad",
  "Preparar el audio", "Enviar a los cascos", "Aplicar", "Releer y comparar"];

let selected = "bateria";
let custom = {};
const chosen = {}; // archivo elegido por aviso
let busy = false, writing = false, danger = false;
let hasBackup = true;

// ---- dibujo ----
function renderSounds() {
  $("sounds").replaceChildren(...Object.entries(SOUNDS).map(([key, s]) => {
    const b = document.createElement("button");
    b.className = "sound";
    b.dataset.sound = key;
    b.setAttribute("aria-pressed", key === selected);
    b.disabled = busy;
    b.innerHTML = `<svg viewBox="0 0 24 24">${s.icon}</svg><strong>${s.name}</strong><small></small>`;
    const label = b.querySelector("small");
    label.textContent = custom[key] ?? `Original ${s.factory}`;
    label.classList.toggle("own", key in custom);
    b.onclick = () => { selected = key; render(); };
    return b;
  }));
}

function render() {
  renderSounds();
  const s = SOUNDS[selected], file = chosen[selected];
  $("soundTitle").textContent = s.name;
  $("soundWhen").textContent = s.when;
  $("fileName").textContent = file ? file.name : "Arrastra un audio o haz clic";
  $("fileInfo").textContent = file ? file.info : "MP3, WAV, M4A u OGG · máximo 3 segundos";
  $("drop").classList.toggle("ready", !!file?.ok);
  for (const id of ["drop", "playOriginal", "restoreOne", "restoreAll", "check", "dangerRestore"]) $(id).disabled = busy;
  $("playMine").disabled = busy || !file?.ok;
  // sin copia de seguridad no hay original con el que comparar ni al que volver
  $("nobackup").hidden = hasBackup;
  $("backup").disabled = busy || $("rehearsal").checked;
  if (!hasBackup) for (const id of ["drop", "playOriginal", "restoreOne", "restoreAll"]) $(id).disabled = true;
  $("apply").disabled = busy || danger || !file?.ok;
  $("rehearsal").disabled = busy || danger;
  $("cancel").hidden = !writing;
}

function resetSteps() {
  $("steps").replaceChildren(...STEPS.map((title, i) => {
    const li = document.createElement("li");
    li.className = "step";
    li.innerHTML = `<b>${i + 1}</b><span>${title}</span><small></small>`;
    return li;
  }));
  $("result").hidden = true;
}

function showStep(e) {
  const li = $("steps").children[e.paso - 1];
  li.className = `step ${e.estado}`;
  li.querySelector("b").textContent = e.estado === "hecho" ? "✓" : e.estado === "error" ? "✕" : e.paso;
  if (e.texto) li.querySelector("small").textContent = `${e.hora} · ${e.texto}`;
  let bar = li.querySelector("progress");
  if (e.estado === "activo" && e.pct != null) {
    if (!bar) { bar = document.createElement("progress"); bar.max = 100; li.append(bar); }
    bar.value = e.pct;
  } else bar?.remove();
  li.scrollIntoView({ block: "nearest" });
  if (e.paso >= 7) $("cancel").hidden = true;
}

function showHeadset(version, battery) {
  document.body.classList.add("online");
  $("link").textContent = $("rehearsal").checked ? "Simulados" : "Conectados";
  $("version").textContent = version;
  $("percent").textContent = `${battery} %`;
  $("charge").style.width = `${battery}%`;
}

function offline(text) {
  document.body.classList.remove("online");
  $("link").textContent = text;
  $("version").textContent = $("percent").textContent = "—";
  $("charge").style.width = "0";
}

function showDanger(text) {
  danger = true;
  $("dangerText").textContent = `${text} Déjalos encendidos y restaura la voz.`;
  $("danger").hidden = false;
}

// ---- motor ----
listen("motor", ({ payload }) => {
  const e = JSON.parse(payload);
  if (e.paso) showStep(e);
  else if (e.cascos) showHeadset(e.cascos, e.bateria);
  else if (e.avance != null) {
    const line = $("result").querySelector("p");
    if (line) line.textContent = `${e.texto}: ${e.avance} %`;
  }
  if (e.personalizados) { custom = e.personalizados; renderSounds(); }
  if (e.copia != null) { hasBackup = e.copia; render(); }
});

async function engine(args, write = false) {
  busy = true;
  writing = write;
  render();
  try {
    return await invoke("motor", { args, ensayo: $("rehearsal").checked, graba: write });
  } catch (error) {
    if (write && !$("rehearsal").checked) showDanger("El motor se detuvo durante la grabación.");
    return { ok: false, peligro: write && !$("rehearsal").checked, texto: String(error) };
  } finally {
    busy = writing = false;
    render();
  }
}

async function check() {
  resetSteps();
  offline("Comprobando…");
  const end = await engine(["detectar"]);
  if (!end.ok) offline("Sin respuesta");
  if (!end.ok) showResult(false, "No se pueden leer los cascos", end.texto);
}

// Convierte cualquier audio a WAV de 16 kHz mono con el propio WebView2 (sin ffmpeg).
async function convert(path, sound, name) {
  const raw = await invoke("leer_audio", { ruta: path });
  let audio;
  try { audio = await new OfflineAudioContext(1, 1, 16000).decodeAudioData(raw); }
  catch { throw "no puedo leer ese archivo de audio"; }
  const length = Math.min(audio.length, 60 * 16000);
  const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
  const wav = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (at, s) => [...s].forEach((c, i) => wav.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); wav.setUint32(4, 36 + length * 2, true); text(8, "WAVEfmt ");
  wav.setUint32(16, 16, true); wav.setUint16(20, 1, true); wav.setUint16(22, 1, true);
  wav.setUint32(24, 16000, true); wav.setUint32(28, 32000, true); wav.setUint16(32, 2, true); wav.setUint16(34, 16, true);
  text(36, "data"); wav.setUint32(40, length * 2, true);
  for (let i = 0; i < length; i++) {
    const v = channels.reduce((sum, c) => sum + c[i], 0) / channels.length;
    wav.setInt16(44 + i * 2, Math.max(-1, Math.min(1, v)) * 32767, true);
  }
  return invoke("guardar_audio", { sonido: sound, nombre: name, datos: Array.from(new Uint8Array(wav.buffer)) });
}

async function prepare(path) {
  const sound = selected;
  const name = path.split(/[\\/]/).pop();
  chosen[sound] = { name, info: "Convirtiendo…", ok: false };
  busy = true;
  render();
  try {
    const wav = await convert(path, sound, name);
    const end = await engine(["preparar", sound, wav, `TEMP/${sound}.wav`]);
    chosen[sound] = { path: wav, name, info: end.texto, ok: end.ok };
  } catch (error) {
    chosen[sound] = { name, info: String(error), ok: false };
    busy = false;
  }
  render();
}

async function backup(confirmed = false) {
  resetSteps();
  showResult(true, "Haciendo la copia de seguridad", "No quites el receptor ni apagues los cascos.");
  const end = await engine(confirmed ? ["copiar", "--confirmar"] : ["copiar"]);
  if (end.ok) {
    showResult(true, "Copia guardada", "Está en la carpeta copia_cascos. Guárdala también en otro sitio y no la compartas.");
  } else if (end.confirmar) {
    showResult(false, "Falta tu confirmación", end.texto);
    $("never").checked = false;
    $("unknownYes").disabled = true;
    $("unknown").showModal();
  } else showResult(false, "No se ha hecho la copia", end.texto);
}

async function play(file) {
  const bytes = await invoke("leer", { nombre: file });
  const audio = new Audio(URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: "audio/wav" })));
  $("wave").classList.add("playing");
  audio.onended = () => $("wave").classList.remove("playing");
  await audio.play();
}

// ---- grabacion ----
function ask(title) {
  if ($("rehearsal").checked) return Promise.resolve(true);
  $("confirmTitle").textContent = title;
  $("risk").checked = false;
  $("yes").disabled = true;
  $("confirm").showModal();
  return new Promise((resolve) => {
    const close = (answer) => { $("confirm").close(); resolve(answer); };
    $("yes").onclick = () => close(true);
    $("no").onclick = () => close(false);
    $("confirm").oncancel = () => resolve(false);
  });
}

async function flash(sound, source) {
  const s = SOUNDS[sound];
  const title = sound === "todo" ? "¿Devolver toda la voz de fábrica?"
    : source === "original" ? `¿Devolver «${s.name}» al original?` : `¿Cambiar el aviso «${s.name}»?`;
  if (!(await ask(title))) return;
  resetSteps();
  const end = await engine(["grabar", sound, source], true);
  if (end.ok) {
    if (!$("rehearsal").checked) { danger = false; $("danger").hidden = true; }
    showResult(true, "Terminado. Pruébalo ahora", null, guide(sound));
  } else {
    if (end.peligro && !$("rehearsal").checked) showDanger(end.texto.replace("NO APAGUES LOS CASCOS. ", ""));
    showResult(false, end.peligro ? "No apagues los cascos" : "No se ha grabado", end.texto);
  }
  render();
}

function guide(sound) {
  const replug = "Si luego la app no los detecta: apágalos, desenchufa y enchufa el receptor y enciéndelos.";
  if (sound === "bateria") return ["Apaga los cascos, espera 5 segundos y enciéndelos.", "Úsalos sin cargar: el aviso sonará cuando quede poca batería.", replug];
  if (sound === "encendido") return ["Apaga los cascos.", "Espera 5 segundos y enciéndelos: debe sonar tu audio.", replug];
  if (sound === "apagado") return ["Con los cascos encendidos, apágalos: debe sonar tu audio.", "Espera 5 segundos y vuelve a encenderlos.", replug];
  return ["Apaga y enciende los cascos: los avisos vuelven a ser los de fábrica.", replug];
}

function showResult(ok, title, text, steps = []) {
  const box = $("result");
  box.className = ok ? "result" : "result bad";
  const head = document.createElement("strong");
  head.textContent = title;
  box.replaceChildren(head);
  if (ok && $("rehearsal").checked) box.append(Object.assign(document.createElement("p"), { textContent: "Era un ensayo: los cascos no han cambiado." }));
  if (text) box.append(Object.assign(document.createElement("p"), { textContent: text }));
  if (steps.length) {
    const list = document.createElement("ol");
    list.append(...steps.map((t) => Object.assign(document.createElement("li"), { textContent: t })));
    box.append(list);
  }
  box.hidden = false;
  $("steps").scrollTop = $("steps").scrollHeight; // que el ultimo paso no quede tapado
}

// ---- eventos ----
$("drop").onclick = async () => { const path = await invoke("elegir_audio"); if (path) await prepare(path); };
listen("tauri://drag-over", () => $("drop").classList.add("over"));
listen("tauri://drag-leave", () => $("drop").classList.remove("over"));
listen("tauri://drag-drop", ({ payload }) => {
  $("drop").classList.remove("over");
  if (!busy && payload.paths?.length) prepare(payload.paths[0]);
});
$("playOriginal").onclick = async () => {
  const sound = selected;
  const end = await engine(["escuchar", sound, `TEMP/original-${sound}.wav`]);
  if (end.ok) await play(`original-${sound}.wav`);
};
$("playMine").onclick = () => play(`${selected}.wav`);
$("apply").onclick = () => flash(selected, chosen[selected].path);
$("restoreOne").onclick = () => flash(selected, "original");
$("restoreAll").onclick = $("dangerRestore").onclick = () => flash("todo", "original");
$("check").onclick = check;
$("backup").onclick = () => backup();
$("never").onchange = () => { $("unknownYes").disabled = !$("never").checked; };
$("unknownNo").onclick = () => $("unknown").close();
$("unknownYes").onclick = () => { $("unknown").close(); backup(true); };
$("cancel").onclick = () => { $("cancel").hidden = true; invoke("cancelar"); };
$("risk").onchange = () => { $("yes").disabled = !$("risk").checked; };
$("rehearsal").onchange = () => {
  $("rehearsing").hidden = !$("rehearsal").checked;
  resetSteps();
  offline("Sin comprobar");
  render();
};

// foto propia de los cascos (opcional, se guarda solo en este equipo)
function showPhoto(data) {
  const img = $("art").querySelector("img") ?? $("art").appendChild(document.createElement("img"));
  img.alt = "Foto de tus cascos";
  img.src = data;
  $("art").querySelector("svg").style.display = "none";
}
$("art").onclick = () => $("photoFile").click();
$("photoFile").onchange = () => {
  const reader = new FileReader();
  reader.onload = () => { showPhoto(reader.result); try { localStorage.setItem("foto", reader.result); } catch { /* demasiado grande: no se recuerda */ } };
  if ($("photoFile").files[0]) reader.readAsDataURL($("photoFile").files[0]);
};
if (localStorage.getItem("foto")) showPhoto(localStorage.getItem("foto"));

$("wave").append(...[10, 18, 28, 16, 36, 24, 32, 14, 26, 34, 20, 12, 22, 8].map((h) => Object.assign(document.createElement("i"), { style: `height:${h}px` })));
resetSteps();
render();
check();
