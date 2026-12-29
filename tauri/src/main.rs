//! Ventana de Razer Voice Studio. No habla con los cascos: lanza motor.py y reenvia sus lineas.
#![windows_subsystem = "windows"]

use std::io::{BufRead, BufReader, Read, Write};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};
use tauri_plugin_dialog::DialogExt;

#[link(name = "kernel32")]
extern "system" {
    fn SetThreadExecutionState(flags: u32) -> u32;
}
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const ES_CONTINUOUS: u32 = 0x8000_0000;
const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;

#[derive(Default)]
struct Engine {
    busy: AtomicBool,
    writing: AtomicBool,
    stdin: Mutex<Option<ChildStdin>>,
}

/// Carpeta que contiene motor.py, buscando desde el ejecutable hacia arriba.
fn root() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    exe.ancestors()
        .find(|dir| dir.join("motor.py").is_file())
        .map(PathBuf::from)
        .ok_or_else(|| "No encuentro motor.py junto al programa. Descomprime el ZIP entero.".into())
}

fn temp() -> PathBuf {
    let dir = std::env::temp_dir().join("razer-voice-studio");
    let _ = std::fs::create_dir_all(&dir);
    dir
}

/// El Python que viaja en el ZIP; desde el codigo fuente, el del PATH.
fn python(root: &std::path::Path) -> PathBuf {
    let bundled = root.join("python").join("python.exe");
    if bundled.is_file() { bundled } else { "python".into() }
}

/// Ejecuta el motor; emite cada linea como evento y devuelve la final.
fn run(app: &AppHandle, args: Vec<String>, ensayo: bool) -> Result<serde_json::Value, String> {
    let root = root()?;
    let mut command = Command::new(python(&root));
    command.args(["-I", "-u", "-X", "utf8"]).arg(root.join("motor.py"));
    for arg in &args {
        match arg.strip_prefix("TEMP/") {
            Some(name) => command.arg(temp().join(name)),
            None => command.arg(arg),
        };
    }
    if ensayo {
        command.arg("--ensayo");
    }
    let mut child = command
        .current_dir(&root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| format!("No puedo arrancar Python. Descomprime el ZIP entero. {e}"))?;
    *app.state::<Engine>().stdin.lock().unwrap() = child.stdin.take();
    let mut stderr = child.stderr.take().unwrap();
    let errors = std::thread::spawn(move || {
        let mut text = String::new();
        let _ = stderr.read_to_string(&mut text);
        text
    });
    let mut last = None;
    for line in BufReader::new(child.stdout.take().unwrap()).lines().map_while(Result::ok) {
        let _ = app.emit("motor", &line);
        if let Ok(value) = serde_json::from_str::<serde_json::Value>(&line) {
            if value.get("fin").is_some() {
                last = Some(value);
            }
        }
    }
    let _ = child.wait();
    app.state::<Engine>().stdin.lock().unwrap().take();
    let errors = errors.join().unwrap_or_default();
    last.ok_or_else(|| {
        let tail: String = errors.chars().rev().take(500).collect::<Vec<_>>().into_iter().rev().collect();
        format!("El motor se ha detenido sin responder. Comprueba que descomprimiste el ZIP entero. {tail}")
    })
}

#[tauri::command]
async fn motor(app: AppHandle, args: Vec<String>, ensayo: bool, graba: bool) -> Result<serde_json::Value, String> {
    // nunca dos motores a la vez sobre los cascos
    if app.state::<Engine>().busy.swap(true, Ordering::SeqCst) {
        return Ok(serde_json::json!({ "ok": false, "peligro": false, "texto": "Hay otra operación en curso." }));
    }
    let writes = graba || args.first().map(String::as_str) == Some("grabar");
    app.state::<Engine>().writing.store(writes, Ordering::SeqCst);
    let handle = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        // el estado de energia es por hilo: se pone y se quita en el mismo
        if writes {
            unsafe { SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) };
        }
        let result = run(&handle, args, ensayo);
        if writes {
            unsafe { SetThreadExecutionState(ES_CONTINUOUS) };
        }
        result
    })
    .await
    .map_err(|e| e.to_string())
    .and_then(|r| r);
    app.state::<Engine>().writing.store(false, Ordering::SeqCst);
    app.state::<Engine>().busy.store(false, Ordering::SeqCst);
    result
}

#[tauri::command]
fn cancelar(engine: State<Engine>) {
    if let Some(stdin) = engine.stdin.lock().unwrap().as_mut() {
        let _ = stdin.write_all(b"cancelar\n");
    }
}

#[tauri::command]
async fn elegir_audio(app: AppHandle) -> Option<String> {
    app.dialog()
        .file()
        .add_filter("Audio", &["mp3", "wav", "m4a", "ogg", "flac", "aac", "opus"])
        .blocking_pick_file()
        .and_then(|file| file.into_path().ok())
        .map(|path| path.to_string_lossy().into_owned())
}

/// Bytes del audio elegido, para que la ventana lo convierta (no hace falta ffmpeg).
#[tauri::command]
fn leer_audio(ruta: String) -> Result<tauri::ipc::Response, String> {
    let path = PathBuf::from(ruta);
    let extension = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
    if !["mp3", "wav", "m4a", "ogg", "flac", "aac", "opus"].contains(&extension.as_str()) {
        return Err("formato no admitido: usa MP3, WAV, M4A, OGG o FLAC".into());
    }
    let size = std::fs::metadata(&path).map_err(|e| e.to_string())?.len();
    if size > 30 * 1024 * 1024 {
        return Err("el archivo es demasiado grande (maximo 30 MB)".into());
    }
    std::fs::read(&path).map(tauri::ipc::Response::new).map_err(|e| e.to_string())
}

/// Guarda el WAV convertido en la carpeta temporal y devuelve su ruta.
#[tauri::command]
fn guardar_audio(sonido: String, nombre: String, datos: Vec<u8>) -> Result<String, String> {
    if !["bateria", "encendido", "apagado"].contains(&sonido.as_str()) {
        return Err("sonido no reconocido".into());
    }
    let name = std::path::Path::new(&nombre).file_name().ok_or("nombre no valido")?.to_string_lossy().into_owned();
    let dir = temp().join(sonido);
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let path = dir.join(format!("{name}.16k.wav"));
    std::fs::write(&path, datos).map_err(|e| e.to_string())?;
    Ok(path.to_string_lossy().into_owned())
}

/// Lee una vista previa de la carpeta temporal propia (solo el nombre, sin rutas).
#[tauri::command]
fn leer(nombre: String) -> Result<Vec<u8>, String> {
    if nombre.contains(['/', '\\', ':']) || !nombre.ends_with(".wav") {
        return Err("nombre no permitido".into());
    }
    std::fs::read(temp().join(nombre)).map_err(|e| e.to_string())
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(Engine::default())
        .invoke_handler(tauri::generate_handler![motor, cancelar, elegir_audio, leer, leer_audio, guardar_audio])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.state::<Engine>().writing.load(Ordering::SeqCst) {
                    api.prevent_close();
                    window.dialog().message("Hay una grabación en curso. Espera a que termine.").show(|_| {});
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("no se pudo abrir la ventana");
}
