"""Motor de la aplicacion. Emite una linea JSON por evento.

python -I -u -X utf8 motor.py detectar
                              escuchar <sonido> <salida.wav>           (aviso original)
                              preparar <sonido> <audio> <salida.wav>   (convierte y deja oir el resultado)
                              grabar <sonido> <audio|original>         (cambia solo ese sonido)
                              grabar todo original                     (toda la voz de fabrica)
<sonido> = bateria | encendido | apagado
Opciones: --ensayo (cascos simulados) --fallo crc|estado|relectura|danada|bateria (solo en ensayo)
La linea "cancelar" por la entrada estandar detiene la grabacion si aun no se ha aplicado.
"""
import array
import contextlib
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import grabador as G  # noqa: E402
import imagen as M  # noqa: E402
import lector as L  # noqa: E402

VERSION = "01 07 00 00"  # unica version probada
CLIPS = 22
# sonido: (evento que lo dispara, clip)
SOUNDS = {"bateria": (0x30, 12), "encendido": (0x01, 16), "apagado": (0x02, 15)}
FRAME = 60
MAX_SECONDS = 3.0
MIN_BATTERY = 30
REGION = M.AUDIO_END - M.AUDIO_FLASH
MAX_IMAGE = 114688
STATE = ROOT / "estado.json"
BACKUPS = ROOT / "copia_cascos"
CODEC = ROOT / "codec" / "barra_codec.exe"
OUT = sys.__stdout__
LOG = None
cancel = threading.Event()


class Stop(Exception):
    pass


def emit(**event):
    event["hora"] = datetime.now().strftime("%H:%M:%S")
    line = json.dumps(event, ensure_ascii=False)
    print(line, file=OUT, flush=True)
    if LOG:
        LOG.write(line + "\n")
        LOG.flush()


def step(number, state, text="", percent=None):
    emit(paso=number, estado=state, texto=text, pct=percent)


# ---- audio ----
def original():
    """La imagen de voz propia de esta unidad, sacada de las dos copias completas."""
    paths = [BACKUPS / n for n in ("flash_1.bin", "flash_2.bin")]
    if not all(p.is_file() for p in paths):
        raise Stop("falta la copia de seguridad de tus cascos (ver «Copia de seguridad» en el README)")
    a, b = (p.read_bytes() for p in paths)
    img = M.from_flash(a)
    if M.from_flash(b) != img:
        raise Stop("las dos copias de seguridad no coinciden")
    check(img)
    return img


def check(img):
    """Clips de una imagen con la estructura de estos cascos."""
    clips = M.read_clips(img)
    if len(clips) != CLIPS or any(M.clip_for_event(img, event) != clip for event, clip in SOUNDS.values()):
        raise ValueError("estructura inesperada")
    return clips


def codec(mode, data, frame=FRAME):
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d, "in"), Path(d, "out")
        src.write_bytes(data)
        r = subprocess.run([str(CODEC), mode, str(src), str(dst), str(frame)], capture_output=True, text=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode or (mode == "d" and r.stdout.split()[-1] != "0"):
            raise Stop("el codificador de voz ha fallado")
        return dst.read_bytes()


def samples(pcm):
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return a


def rms(a):
    return math.sqrt(sum(x * x for x in a) / max(1, len(a)))


def write_wav(path, pcm):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)


def make_clip(audio, reference):
    """Audio del usuario -> clip de los cascos (16 kHz mono, sin silencios, nivel del original)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise Stop("no encuentro ffmpeg")
    r = subprocess.run([ffmpeg, "-v", "error", "-t", "60", "-i", str(audio), "-vn", "-ac", "1", "-ar", "16000",
                        "-f", "s16le", "-"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode or not r.stdout:
        raise Stop("no puedo leer ese archivo de audio")
    a = samples(r.stdout)
    loud = [i for i, x in enumerate(a) if abs(x) > 300]
    if not loud:
        raise Stop("el audio esta en silencio")
    a = a[max(0, loud[0] - 320) : loud[-1] + 320]
    seconds = len(a) / 16000
    a = a[: int(MAX_SECONDS * 16000)]
    target = rms(samples(codec("d", reference[6:], reference[5] * 12)))
    gain = min(target / rms(a), 32000 / max(abs(x) for x in a))
    fade = min(480, len(a))
    out = array.array("h", (int(x * gain * min(1.0, (len(a) - i) / fade)) for i, x in enumerate(a)))
    out.extend([0] * (-len(out) % 320 + 320))  # trama completa y una mas por el retardo del codificador
    frames = codec("e", out.tobytes())
    if len(frames) != len(out) // 320 * FRAME:
        raise Stop("el codificador ha devuelto un tamano inesperado")
    clip = b"\0\0\0" + struct.pack("<H", len(frames)) + bytes([FRAME // 12]) + frames
    codec("d", frames)  # debe decodificar sin errores
    return clip, seconds


def known(img):
    """La voz instalada solo puede diferir de la copia en los tres sonidos que cambia la app."""
    ours = {clip for _, clip in SOUNDS.values()}
    mine, factory = check(img), M.read_clips(original())
    if any(mine[i] != factory[i] for i in range(CLIPS) if i not in ours):
        raise ValueError("hay sonidos que la app no ha cambiado y no coinciden con tu copia")
    return mine


def build(installed, sound, audio):
    """Imagen nueva: la instalada con un unico sonido sustituido."""
    if sound == "todo":
        return original()
    number = SOUNDS[sound][1]
    factory = M.read_clips(original())
    clips = list(known(installed))
    clips[number] = factory[number] if audio == "original" else make_clip(audio, factory[number])[0]
    img = M.build(installed, clips)
    if M.read_clips(img) != clips or M.from_flash(bytes(M.AUDIO_FLASH) + img) != img or len(img) > MAX_IMAGE:
        raise Stop("la imagen creada no es coherente")
    return img


def custom():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember(sound, audio):
    names = {} if sound == "todo" else custom()
    if sound != "todo":
        names.pop(sound, None)
        if audio != "original":
            names[sound] = Path(audio).name
    STATE.write_text(json.dumps(names, ensure_ascii=False), encoding="utf-8")
    emit(personalizados=names)


# ---- cascos ----
class Real(G.Grabador):
    def report(self, stage, percent=None):
        if cancel.is_set():
            raise OSError("cancelado por el usuario")
        texts = {"borrar": "Borrando la zona temporal", "cargar": "Enviando el audio a la zona temporal",
                 "crc": "Los cascos comprueban el CRC"}
        if stage == "aplicar":
            step(6, "hecho", "Audio enviado y CRC correcto", 100)
            step(7, "activo", "Aplicando. No apagues los cascos ni quites el receptor.")
        elif stage != "cargar" or percent % 4 == 0 or percent >= 100:
            step(6, "activo", texts[stage], min(percent, 100) if percent is not None else None)


class Fake(Real):
    """Ensayo: cascos en memoria. No toca el USB."""

    def __init__(self, fault):
        G.Simulado.__init__(self, corrupt=fault == "crc", state=1 if fault == "estado" else 0)
        self.fault = fault or ""
        self.memory = bytearray(original().ljust(REGION, b"\xff"))
        if "danada" in self.fault:
            self.memory[0x200] ^= 1

    transmit = G.Simulado.transmit
    frames = G.Simulado.frames

    def answer(self, group, seq, body):
        G.Simulado.answer(self, group, seq, body)
        if group == 6 and body[2] == 0x37:
            time.sleep(0.008)
        if group == 6 and body[2] == 0x39 and self.state == 0:
            self.memory = bytearray(bytes(self.loaded[: self.length]).ljust(REGION, b"\xff"))
            if self.fault == "relectura":
                self.memory[0x200] ^= 1

    def route(self, to_headset):
        return True

    def version(self):
        return bytes.fromhex("0107000001070000")

    def max_len(self):
        return True

    def read_block(self, addr, count):
        time.sleep(0.001)
        start = addr - M.AUDIO_FLASH
        return bytes(self.memory[start : start + count])


def battery(dev):
    if isinstance(dev, Fake):
        return 10 if "bateria" in dev.fault else 42
    f = dev.request(0x08, G.BATTERY_GET, lambda f, s: len(f) >= 14 and f[2] == 8 and f[10] == 0x21)
    return f[13] if f else None


def connect(fault, rehearsal):
    step(1, "activo", "Buscando el receptor 1532:0550")
    if rehearsal:
        dev = Fake(fault)
    else:
        L.allowed = G.allowed
        try:
            dev = Real()
        except (SystemExit, OSError) as e:
            raise Stop(str(e))
    step(1, "hecho", "Receptor Razer Barracuda X 2.4 (simulado)" if rehearsal else "Receptor Razer Barracuda X 2.4")
    return dev


def check_headset(dev):
    step(2, "activo", "Comprobando los cascos")
    if not dev.route(1):
        raise Stop("los cascos no responden: enciéndelos en modo 2,4 GHz")
    v = dev.version()
    if v is None:
        raise Stop("los cascos no contestan. Apágalos, desenchufa y enchufa el receptor USB y enciéndelos.")
    version = v.hex(" ")[:11]
    level = battery(dev)
    emit(cascos=version, bateria=level)
    if version != VERSION:
        raise Stop(f"versión {version} no probada (solo {VERSION}); no se escribe nada")
    step(2, "hecho", f"Barracuda X, versión {version}, batería {level} %")
    return level


def read_flash(dev, length, number, text):
    if dev.max_len() is None:
        raise Stop("los cascos no confirman el tamaño de lectura")
    data, retries, shown = bytearray(), 0, -1
    while len(data) < length:
        block = dev.read_block(M.AUDIO_FLASH + len(data), min(L.CHUNK, length - len(data)))
        if block is None:
            retries += 1
            if retries > 40:
                raise Stop("demasiados fallos al leer los cascos")
            time.sleep(0.2)
            continue
        data += block
        percent = len(data) * 100 // length
        if percent // 5 != shown:
            shown = percent // 5
            step(number, "activo", text, percent)
    return bytes(data)


def flash_job(sound, audio, rehearsal, fault):
    dev = connect(fault, rehearsal)
    current, applied, damaged = 2, False, False
    try:
        level = check_headset(dev)
        # restaurar la voz original no se bloquea por bateria
        if audio != "original" and (level is None or level < MIN_BATTERY):
            raise Stop(f"batería insuficiente ({level} %): carga hasta al menos {MIN_BATTERY} %")
        current = 3
        step(3, "activo", "Leyendo la voz instalada")
        installed = read_flash(dev, REGION, 3, "Leyendo la voz instalada")
        folder = BACKUPS / ("ensayo" if rehearsal else "historial")
        folder.mkdir(parents=True, exist_ok=True)
        saved = folder / f"antes_{datetime.now():%Y%m%d-%H%M%S}.bin"
        saved.write_bytes(installed)
        now = None
        try:
            now = M.from_flash(bytes(M.AUDIO_FLASH) + installed)
            known(now)
            step(3, "hecho", f"Voz instalada correcta: {CLIPS} sonidos")
        except (ValueError, struct.error) as e:
            damaged = True
            if sound != "todo":
                raise Stop(f"la voz instalada no es la esperada ({e}). Usa «Restaurar todo».")
            step(3, "hecho", "La voz instalada no es la esperada; se restaurará la de fábrica")
        current = 4
        step(4, "activo", "Comprobando tu copia de seguridad")
        original()
        step(4, "hecho", "Las dos copias coinciden; estado actual guardado")
        current = 5
        step(5, "activo", "Preparando la imagen de voz")
        img = build(now, sound, audio)
        step(5, "hecho", f"Imagen lista ({len(img)} bytes, 0 errores)")
        current = 6
        step(6, "activo", "Entrando en modo de actualización")
        if cancel.is_set():
            raise Stop("cancelado por el usuario")
        try:
            dev.flash(img)
        finally:
            applied = dev.outcome is not None
        current = 7
        if dev.outcome == "ok":
            step(7, "hecho", "Los cascos confirman la actualización (estado 0)")
        else:
            step(7, "error", "No ha llegado la confirmación; compruebo leyendo")
        current = 8
        step(8, "activo", "Releyendo para comprobar. No apagues los cascos.")
        dev.route(1)
        after = read_flash(dev, REGION, 8, "Releyendo para comprobar. No apagues los cascos.")
        if after != img.ljust(REGION, b"\xff"):
            raise Stop("lo grabado NO coincide con lo enviado")
        step(8, "hecho", "Lo grabado es idéntico, byte a byte")
        if not rehearsal:
            remember(sound, audio)
        emit(fin=True, ok=True, peligro=False, texto="Terminado. Ya puedes probar el sonido.")
    except (Stop, OSError, ValueError) as e:
        step(7 if applied and current == 6 else current, "error", str(e))
        danger = applied or damaged
        emit(fin=True, ok=False, peligro=danger,
             texto=("NO APAGUES LOS CASCOS. " if danger else "No se ha cambiado la voz instalada. ") + str(e))
    finally:
        try:
            dev.route(0)
        except OSError:
            pass


def main():
    global LOG
    args = sys.argv[1:]
    fault = None
    if "--fallo" in args:
        i = args.index("--fallo")
        fault = args[i + 1]
        del args[i : i + 2]
    rehearsal = "--ensayo" in args
    args = [a for a in args if a != "--ensayo"]
    command = args[0]
    try:
        if command == "detectar":
            emit(personalizados=custom())
            dev = connect(None, rehearsal)
            try:
                check_headset(dev)
                emit(fin=True, ok=True, texto="Cascos compatibles.")
            finally:
                dev.route(0)
        elif command == "escuchar":
            clip = M.read_clips(original())[SOUNDS[args[1]][1]]
            write_wav(args[2], codec("d", clip[6:], clip[5] * 12))
            emit(fin=True, ok=True, texto="original")
        elif command == "preparar":
            clip, seconds = make_clip(args[2], M.read_clips(original())[SOUNDS[args[1]][1]])
            write_wav(args[3], codec("d", clip[6:]))
            note = f" (recortado a {MAX_SECONDS:.0f} s)" if seconds > MAX_SECONDS else ""
            emit(fin=True, ok=True, texto=f"Audio listo: {min(seconds, MAX_SECONDS):.2f} s{note}")
        elif command == "grabar":
            (ROOT / "registro").mkdir(exist_ok=True)
            LOG = open(ROOT / "registro" / f"{datetime.now():%Y%m%d-%H%M%S}{'-ensayo' if rehearsal else ''}.log",
                       "w", encoding="utf-8")
            threading.Thread(target=lambda: any(line.strip() == "cancelar" and (cancel.set() or True)
                                                for line in sys.stdin), daemon=True).start()
            with contextlib.redirect_stdout(LOG):  # las trazas del grabador van al registro
                if args[1] not in (*SOUNDS, "todo") or (args[1] == "todo" and args[2] != "original"):
                    raise Stop("sonido no reconocido")
                flash_job(args[1], args[2], rehearsal, fault)
    except (Stop, OSError, ValueError) as e:
        if command == "detectar":
            step(2, "error", str(e))
        emit(fin=True, ok=False, peligro=False, texto=str(e))


if __name__ == "__main__":
    main()
