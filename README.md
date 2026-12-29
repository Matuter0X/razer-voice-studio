# Razer Voice Studio

Cambia los avisos de voz de unos **Razer Barracuda X (2022)** por tus propios sonidos: batería baja, encendido y apagado.

> [!WARNING]
> **Proyecto no oficial, sin relación con Razer Inc.** «Razer» y «Barracuda» son marcas de sus propietarios.
> La aplicación **escribe en la memoria de los cascos**. Si algo falla pueden quedar inutilizados y perder la garantía. Se ofrece tal cual, sin garantías; la usas bajo tu responsabilidad.

![Pantalla principal](docs/captura.png)

## Qué hace

- Cambia **un aviso cada vez**; los demás se quedan como estaban.
- Te deja escuchar el original y cómo sonará el tuyo antes de grabar.
- Muestra cada uno de los 8 pasos de la grabación y relee los cascos para comprobarla byte a byte.
- Devuelve un aviso, o toda la voz, al estado de tu copia de seguridad.
- Tiene un **modo ensayo** que simula todo sin tocar los cascos.

| Aviso | Cuándo suena | Original |
|---|---|---|
| Batería baja | Queda poca batería | «Low Battery» |
| Encendido | Al encender los cascos | «Power on» |
| Apagado | Al apagar los cascos | «Power off» |

## Compatibilidad

| | |
|---|---|
| Modelo | Razer Barracuda X (2022) |
| Conexión | Receptor USB de 2,4 GHz (`1532:0550`) |
| Versión de los cascos | `01 07 00 00` |
| Sistema | Windows 10 u 11 de 64 bits |

Con cualquier otra versión o modelo la aplicación se detiene sin grabar. **No la fuerces.**

### Estado de las pruebas

Probado en **una sola unidad**. El cambio de «Batería baja» y el de la voz completa se han grabado en cascos reales. «Encendido» se ha grabado solo como parte de una voz completa de prueba. **«Apagado» nunca se ha cambiado en cascos reales**; solo en simulación.

## Instalación

### 1. Requisitos

- [Python 3.10 o posterior](https://www.python.org/downloads/) (marca «Add python.exe to PATH» al instalarlo).
- [ffmpeg](https://ffmpeg.org/download.html) en el PATH. Por ejemplo: `winget install Gyan.FFmpeg`
- [WebView2](https://developer.microsoft.com/microsoft-edge/webview2/), que Windows 11 ya trae.

### 2. Descarga

Descarga el ZIP de la [última versión](https://github.com/Matuter0X/razer-voice-studio/releases/latest) y descomprímelo, por ejemplo en `C:\RazerVoiceStudio`.

`RazerVoiceStudio.exe` **no funciona suelto**: necesita los archivos de su carpeta. Para tenerlo a mano, crea un acceso directo. El ejecutable no está firmado, así que Windows puede mostrar un aviso de SmartScreen. Si prefieres no confiar en él, [compílalo tú](#compilar-desde-el-código).

### 3. Copia de seguridad (obligatoria, antes de nada)

La aplicación no incluye la voz de fábrica: la toma de **tus propios cascos**. Haz la copia mientras conserven la voz original, porque es lo único a lo que podrás volver.

Enciende los cascos en modo 2,4 GHz, abre PowerShell en la carpeta y ejecuta, una orden tras otra:

```powershell
mkdir copia_cascos
```

```powershell
python -I lector.py volcar copia_cascos/flash_1.bin
```

```powershell
python -I lector.py volcar copia_cascos/flash_2.bin
```

Cada copia tarda unos minutos y termina mostrando un valor `sha256`. Los dos deben ser **iguales**. Si no lo son, borra ambos archivos y repite; no grabes nada con copias distintas.

> [!IMPORTANT]
> Guarda `flash_1.bin` y `flash_2.bin` también en otro sitio. Son únicos de tu unidad e incluyen datos como su dirección Bluetooth: **no los compartas** ni los subas a ningún sitio.

## Uso

1. Enciende los cascos, ciérralos a llamadas y música, y abre `RazerVoiceStudio.exe`.
2. Comprueba que a la izquierda aparezcan **Conectados**, la versión y la batería. Para grabar hace falta al menos un 30 %.
3. Elige el aviso: Batería baja, Encendido o Apagado.
4. Arrastra un audio o haz clic para elegirlo (MP3, WAV, M4A, OGG, FLAC). Se usan como máximo **3 segundos**; para el apagado recomendamos alrededor de 1.
5. Escúchalo con **Así sonará**.
6. Pulsa **Grabar en los cascos**, lee las indicaciones y acepta el riesgo.
7. Espera a ver **Terminado**. No cierres la ventana, no quites el receptor ni suspendas el equipo.
8. Sigue los pasos de prueba que aparecen en pantalla.

La primera vez, activa **Modo ensayo** y recorre el proceso completo sin tocar los cascos.

## Volver al original

- **Un aviso:** selecciónalo y pulsa «Devolver este aviso al original».
- **Toda la voz:** «Restaurar todo de fábrica».

## Problemas frecuentes

| Qué pasa | Qué hacer |
|---|---|
| «Los cascos no contestan», aunque el audio suena | Apágalos, desenchufa el receptor 10 segundos, enchúfalo y enciéndelos. |
| Aviso rojo **No apagues los cascos** | Déjalos encendidos y pulsa «Restaurar todo». |
| «Falta la copia de seguridad» | Completa el paso 3 de la instalación. |
| «No encuentro ffmpeg» | Instálalo y vuelve a abrir la aplicación. |
| La versión no es `01 07 00 00` | Tu unidad no está soportada. |

## Privacidad

No usa internet ni envía datos. Los registros de cada grabación se guardan en la carpeta `registro`, en tu equipo.

## Cómo está hecho

| Archivo | Función |
|---|---|
| `ui/`, `tauri/` | Ventana (Tauri 2, HTML, CSS y JavaScript). No habla con los cascos. |
| `motor.py` | Comprobaciones, preparación del audio y secuencia de grabación. |
| `lector.py` | Lectura por USB con una lista cerrada de órdenes. No puede escribir. |
| `grabador.py` | Añade las órdenes de escritura de audio. |
| `imagen.py` | Formato de la imagen de voz. |
| `codec/` | Codificador de voz de los cascos (variante de G.722.1). |
| `ensayos.py` | Pruebas con cascos simulados: `python -I -X utf8 ensayos.py` (necesita la copia de seguridad). |

## Compilar desde el código

**Ventana** (necesita [Rust](https://rustup.rs) y las Build Tools de Visual Studio con C++). Usa una ruta corta: con rutas muy largas el enlazador falla con `LNK1104`.

```powershell
cargo build --release --manifest-path tauri/Cargo.toml
```

El resultado queda en `tauri/target/release/razer-voice-studio.exe`; cópialo a la carpeta principal como `RazerVoiceStudio.exe`.

**Codec** (necesita `gcc` de MinGW-w64):

```powershell
git clone https://github.com/freeswitch/libg7221 ..\libg7221
```

```powershell
git -C ..\libg7221 checkout b1a2f1bdb1bfc96b543cc74a6a6f44b6785784ff
```

```powershell
python -I codec/build.py ..\libg7221 ..\libg7221-build
```

## Componentes de terceros

`codec/barra_codec.exe` enlaza [libg7221](https://github.com/freeswitch/libg7221) (commit `b1a2f1bd`), con licencia LGPL-2.1 y con los cambios que aplica [`codec/build.py`](codec/build.py). El texto de la licencia está en [`codec/LGPL-2.1.txt`](codec/LGPL-2.1.txt) y el aviso original del proyecto en [`codec/COPYING.libg7221`](codec/COPYING.libg7221). Según ese aviso, G.722.1 está sujeto a patentes de Polycom en la mayoría de países, que ofrece una licencia sin regalías bajo ciertas condiciones: revísalas antes de redistribuir o dar uso comercial.

## Licencia

El código propio de este proyecto se publica con la licencia [PolyForm Noncommercial 1.0.0](LICENSE): puedes usarlo, modificarlo y compartirlo **solo con fines no comerciales**. No se permite venderlo. La licencia no cubre los componentes de terceros (libg7221, LGPL-2.1) ni concede derechos sobre las marcas o el firmware de Razer.
