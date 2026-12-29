"""Motor de la aplicacion. Emite una linea JSON por evento.

python -I -u -X utf8 motor.py detectar
                              copiar [--confirmar]                     (copia de la voz; no graba)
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
import hashlib
import json
import math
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
# SHA-256 de los 22 clips de fabrica: solo huellas, para no tomar una voz ya modificada como original
FACTORY = (
    "2b7fc8ebaf29adbe89d08a217d911993cdf225d36edc67687c1275641f5717d4",
    "670e35248289e5639a42ec8203ff4a9cc275e80c3dc8265f511ee481f777c90c",
    "8941f66e2b99e329ed726622d3973fe301d2548f8496cc4472f7be197501e18b",
    "c09d935934df151831235c372bac8d3deaa8a533e18c7c46d789150b34a8098f",
    "73d6f91a1740c0cf6bc5de39c2e99958676f8ff2d2022d6dd153dd721a0cce86",
    "3b129730982e878ccb1301be0081684b3c909fb7531c0e2587b5b4a8be92da24",
    "5182bcb4b5a3d3004492d06574e044a7130cba500e85b23614a12cb3b57a8a6c",
    "acbb6136db38a647091c50ce240bfbe125c84b603a490009aa8815b41205bd97",
    "bae96978a36a755ee911be8b62debc4021b8115251a6f14de74fc407ab371c7a",
    "39ecbf66ac0fb28fa8fbaab2ea28ed6905a67f5d669671a023af92cf92f562d6",
    "112c533444e427834764970391de670112fa2eab2c0b5542b4583fc258885431",
    "46fc4c99a8ada3a8d03a0ede0b620a3379d1996d7c8d40faa21638a189a84bed",
    "01a329472ce8c793f0192eb9fe32b8e04c59b8910fea36328020ee2daef68a83",
    "6e777dba04da423ab611e6d929b607679089abf09c9de5d6c703c2301996e6cc",
    "7a643ab75acb0276d5489dd0d08ea0be53c12a99eae45928d8d60bfa7116c8f1",
    "67e2bfd33333145dea06abf0e692c01f368856894bbb7080ad4ffb9804d0511a",
    "4ac8397d52ff52742553c8263a7b5c8c622c1414407f99c0096632bf5a7fab0b",
    "2d7fb7f5c95f825301db06e4e52180268a5d35b98b3ad52f491c85d3209bd1e2",
    "75a9ff13802cf0217b91317a2da8c6e307410a8320f1054499b1c3d119ee3a5a",
    "8fdc6a1413a6bbd165e0d3d58036288fad65c44224b1908af0fbfa9d320fdb63",
    "fd8cbf8188885effbe97ad563ad07f871e77aa172ea179b1e20248f4f10675ec",
    "40ffe6087d79b494ed1f0107f6a7c7717d5b2a990bde078fe2baed1e16dfdd4d",
)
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
        raise Stop("falta la copia de seguridad de tus cascos: usa el botón «Hacer copia de seguridad»")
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


def read_audio(path):
    """WAV de 16 kHz mono que prepara la ventana a partir del archivo del usuario."""
    try:
        with wave.open(str(path), "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
                raise Stop("formato de audio no admitido")
            return w.readframes(60 * 16000)
    except (wave.Error, EOFError):
        raise Stop("no puedo leer ese archivo de audio")


def make_clip(audio, reference):
    """Audio del usuario -> clip de los cascos (sin silencios, nivel del original)."""
    a = samples(read_audio(audio))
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
            names[sound] = Path(audio).name.removesuffix(".16k.wav")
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
    """number=None: progreso suelto, fuera de los 8 pasos."""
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
            if number is None:
                emit(avance=percent, texto=text)
            else:
                step(number, "activo", text, percent)
    return bytes(data)


def has_backup():
    return all((BACKUPS / n).is_file() for n in ("flash_1.bin", "flash_2.bin"))


def voice_state(clips):
    """'fabrica', 'modificada' (solo cambian sonidos que edita la app) o 'distinta' (otra variante)."""
    ours = {clip for _, clip in SOUNDS.values()}
    same = [hashlib.sha256(c).hexdigest() == h for c, h in zip(clips, FACTORY)]
    if all(same):
        return "fabrica"
    return "modificada" if all(ok for i, ok in enumerate(same) if i not in ours) else "distinta"


def save_backup(first, second, confirmed):
    """Guarda las dos lecturas de la zona de voz. Nunca sobrescribe."""
    images = [bytes(M.AUDIO_FLASH) + data for data in (first, second)]
    voice = M.from_flash(images[0])
    if M.from_flash(images[1]) != voice:
        raise Stop("las dos lecturas no coinciden; vuelve a intentarlo")
    state = voice_state(check(voice))
    if state == "modificada":
        raise Stop("tus cascos ya tienen sonidos cambiados, así que esta no sería la voz de fábrica. "
                   "Copia aquí la carpeta copia_cascos de tu instalación anterior.")
    if state == "distinta" and not confirmed:
        return False
    BACKUPS.mkdir(exist_ok=True)
    targets = [BACKUPS / n for n in ("flash_1.bin", "flash_2.bin")]
    if any(t.exists() for t in targets):
        raise Stop("ya hay archivos en copia_cascos; no se sobrescriben. Muévelos a otra carpeta.")
    temps = [t.with_suffix(".tmp") for t in targets]
    for temp, image in zip(temps, images):
        temp.write_bytes(image)
    for temp, target in zip(temps, targets):
        temp.rename(target)
    return True


def backup_job(confirmed):
    if has_backup():
        raise Stop("ya hay una copia de seguridad; no se sobrescribe")
    dev = connect(None, False)
    try:
        check_headset(dev)
        first, second = (read_flash(dev, REGION, None, f"Leyendo la voz, pasada {i} de 2") for i in (1, 2))
    finally:
        dev.route(0)
    if save_backup(first, second, confirmed):
        emit(copia=True)
        emit(fin=True, ok=True, texto="Copia de seguridad guardada.")
    else:
        emit(fin=True, ok=False, confirmar=True, peligro=False,
             texto="La voz de tus cascos no coincide con la de fábrica conocida.")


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
            emit(personalizados=custom(), copia=has_backup())
            dev = connect(None, rehearsal)
            try:
                check_headset(dev)
                emit(fin=True, ok=True, texto="Cascos compatibles.")
            finally:
                dev.route(0)
        elif command == "copiar":
            if rehearsal:
                raise Stop("la copia se hace con los cascos reales: desactiva el modo ensayo")
            backup_job("--confirmar" in args)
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
