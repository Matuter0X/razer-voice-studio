"""Graba una imagen de voz en unos Barracuda X (receptor 1532:0550), con las ordenes del actualizador oficial.

Solo puede: borrar la zona TEMPORAL, cargarla, pedir su CRC y aplicar. No tiene ordenes de escritura
directa en memoria, borrado de sectores, MP_DATA ni reinicio.

Uso: python -I grabador.py ensayo <imagen>    (cascos simulados, no envia nada)
     python -I grabador.py estado             (version y bateria; no escribe)
     python -I grabador.py grabar <imagen>
"""
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imagen as M  # noqa: E402
import lector as L  # noqa: E402

BLOCK = 228  # bytes de imagen por orden de carga (tamano maximo 240, alineado a 4)
CHUNK = 59  # bytes de una orden en cada informe HID
BATTERY_GET = b"\x03\x21\x00\x00"

OTA_ENTER, OTA_EXIT = b"\x02\x00\x30\x01", b"\x02\x00\x30\x00"
ERASE_LOAD_REGION = b"\x01\x00\x35"
UPDATE = b"\x02\x00\x39\x00"
_read_only = L.allowed


def allowed(group, body):
    """Lo del lector, mas las ordenes de grabacion por la zona temporal."""
    if _read_only(group, body):
        return True
    if group == 0x08:
        return body == BATTERY_GET
    if group != 0x06:
        return False
    if body in (OTA_ENTER, OTA_EXIT, ERASE_LOAD_REGION, UPDATE):
        return True
    if len(body) == 8 and body[:4] == b"\x06\x00\x36\x00":  # longitud de lo que se va a cargar
        return True
    if len(body) == 7 and body[:3] in (b"\x05\x00\x3d", b"\x05\x00\x38"):  # CRC de la zona temporal
        return True
    return len(body) == 3 + BLOCK and body[:3] == struct.pack("<HB", BLOCK + 1, 0x37)  # carga


def crc_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def reports(payload):
    for i in range(0, len(payload), CHUNK):
        piece = payload[i : i + CHUNK]
        report = bytearray(L.REPORT)
        report[0:3] = (0x02, 0x80, len(piece))
        report[5 : 5 + len(piece)] = piece
        crc = crc_xmodem(report)
        report[3], report[4] = crc & 0xFF, crc >> 8
        yield bytes(report)


class Grabador(L.Dongle):
    outcome = None  # "ok" o "incierto" tras aplicar

    def report(self, stage, percent=None):
        """Aviso de progreso; la aplicacion lo sustituye."""

    def transmit(self, report):
        for attempt in range(4):
            if attempt:
                time.sleep(0.05)
            self.write(report)
            status = L.C.create_string_buffer(L.REPORT)
            status[0] = b"\x02"
            if not L.hid.HidD_GetInputReport(self.h, status, L.REPORT):
                raise OSError(L.C.get_last_error(), "sin confirmacion del puente")
            if status.raw[1:2] == b"O":
                return
            if status.raw[1:2] != b"F":
                break
        raise OSError(f"el puente rechaza el informe ({status.raw[:2].hex()})")

    def send(self, group, body):
        if not allowed(group, body):
            raise PermissionError(f"orden no permitida: grupo {group:02x} {body[:8].hex()}")
        self.seq = self.seq % 127 + 1
        for report in reports(bytes([0x50, 0x41, group, self.seq]) + body):
            self.transmit(report)
        return self.seq

    def command(self, body, timeout=3.0, minimum=13, name=""):
        """Orden de grabacion; exige confirmacion con estado 0."""
        f = self.request(0x06, body, lambda f, s: f[2] != 6 and len(f) >= minimum and f[10] == 6 and f[11] == 0x80 | s,
                         timeout)
        if f is None:
            raise OSError(f"{name}: sin respuesta")
        if f[12] != 0:
            raise OSError(f"{name}: estado {f[12]:#x}" + (" (los cascos estan en una llamada)" if f[12] == 0xFD else ""))
        return f

    def flash(self, img):
        applied = False
        try:
            self.command(OTA_ENTER, name="entrar en modo de actualizacion")
        except OSError as e:  # el actualizador oficial descarta este resultado y sigue
            print(e, "(se continua, como el actualizador)")
        try:
            self.wait_event(0x30, 1.0)  # como el actualizador: espera el aviso y sigue aunque no llegue
            self.report("borrar")
            self.command(ERASE_LOAD_REGION, 25.0, name="borrar zona temporal")
            self.command(b"\x06\x00\x36\x00" + struct.pack("<I", len(img)), name="anunciar longitud")
            for i in range(0, len(img), BLOCK):
                data = img[i : i + BLOCK].ljust(BLOCK, b"\xff")
                self.command(struct.pack("<HB", BLOCK + 1, 0x37) + data, name=f"cargar {i:#x}")
                self.report("cargar", (i + BLOCK) * 100 // len(img))
                if i % (BLOCK * 56) == 0:
                    print(f"cargando {i * 100 // len(img)}%", flush=True)
            self.report("crc")
            self.verify(img)
            self.report("aplicar")  # ultimo punto en el que aun se puede cancelar
            print("CRC correcto. Aplicando: no apagues los cascos ni quites el receptor.", flush=True)
            applied = True
            self.apply()
        finally:
            if not applied:
                print("Abortado antes de aplicar; la voz instalada no se ha tocado.")
                try:
                    self.command(OTA_EXIT, name="salir del modo de actualizacion")
                except OSError as e:  # sin ocultar el error original
                    print(e)

    def verify(self, img):
        length = struct.pack("<I", len(img))
        try:
            f = self.command(b"\x05\x00\x3d" + length, minimum=17, name="CRC32")
            got, want = struct.unpack_from("<I", f, 13)[0], crc32_mpeg2(img)
        except OSError as e:
            print(e, "-> pruebo CRC16")
            f = self.command(b"\x05\x00\x38" + length, minimum=15, name="CRC16")
            got, want = struct.unpack_from("<H", f, 13)[0], crc_xmodem(img)
        print(f"CRC enviado {want:#x}, los cascos calculan {got:#x}")
        if got != want:
            raise OSError("el CRC no coincide")

    def wait_event(self, code, seconds):
        """Espera un aviso 50 49 06 con ese codigo; devuelve su byte de estado, o None."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for f in self.frames(max(1, (end - time.monotonic()) * 1000)):
                print("  <", f.hex(" "))
                if f[2] == 6 and len(f) > 11 and f[10] == code:
                    return f[11]
        return None

    def apply(self):
        """Aplica y escucha el aviso de fin (hasta 30 s). No se reenvia nunca."""
        try:
            self.outcome = "incierto"
            self.send(0x06, UPDATE)
            self.outcome = "incierto"
            state = self.wait_event(0x39, 30)
        except OSError as e:  # los cascos pueden reiniciarse y cortar la conexion
            print("RESULTADO INCIERTO, conexion cortada al aplicar:", e)
            return
        if state == 0:
            self.outcome = "ok"
            print("los cascos anuncian el fin de la actualizacion, estado 0 (correcto)")
        elif state is None:
            print("RESULTADO INCIERTO: no ha llegado el aviso de fin")
        else:
            raise OSError(f"los cascos anuncian un fallo al aplicar, estado {state:#x}")


def crc32_mpeg2(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


class Simulado(Grabador):
    """Cascos falsos: comprueban cada informe, rehacen lo cargado y responden. No toca el USB."""

    def __init__(self, corrupt=False, state=0):
        self.state = state
        self.seq, self.trace, self.pending_bytes, self.replies = 0, False, b"", []
        self.loaded, self.length, self.applied, self.log, self.corrupt = bytearray(), 0, False, [], corrupt

    def transmit(self, report):
        assert len(report) == 64 and report[:2] == b"\x02\x80" and report[2] <= CHUNK
        clean = bytearray(report)
        clean[3:5] = b"\0\0"
        assert crc_xmodem(clean) == report[3] | report[4] << 8
        self.pending_bytes += report[5 : 5 + report[2]]
        head = self.pending_bytes
        if len(head) >= 6 and len(head) >= 6 + struct.unpack_from("<H", head, 4)[0]:
            self.pending_bytes = b""
            self.answer(head[2], head[3], head[4:])

    def answer(self, group, seq, body):
        data = b""
        if group == 6:
            cmd = body[2]
            self.log.append(cmd)
            if cmd == 0x36:
                self.length = struct.unpack_from("<I", body, 4)[0]
            elif cmd == 0x37:
                self.loaded += body[3:]
            elif cmd == 0x3D:
                data = struct.pack("<I", crc32_mpeg2(bytes(self.loaded[: self.length])) ^ self.corrupt)
            elif cmd == 0x39:
                self.applied = True
                self.replies.append(b"PI\x06\0\0\0\0\0\x02\0\x39" + bytes([self.state]))
                return
        payload = bytes([group, 0x80 | seq, 0]) + data
        self.replies.append(b"PI\x01\0\0\0\0\0" + struct.pack("<H", len(payload)) + payload)

    def frames(self, timeout_ms):
        out, self.replies = self.replies, []
        return out


def load(path):
    img = Path(path).read_bytes()
    if M.from_flash(bytes(M.AUDIO_FLASH) + img) != img:
        raise SystemExit("la imagen no es coherente")
    M.read_clips(img)
    return img


def rehearse(path):
    img = load(path)
    sim = Simulado()
    sim.flash(img)
    print("ensayo: cargado identico:", bytes(sim.loaded[: len(img)]) == img, "| aplicado:", sim.applied,
          "| relleno solo ff:", set(sim.loaded[len(img) :]) <= {0xFF})
    print("ensayo: secuencia", [hex(c) for c in dict.fromkeys(sim.log)], "| cargas:", sim.log.count(0x37))
    bad = Simulado(corrupt=True)
    try:
        bad.flash(img)
    except OSError as e:
        print("ensayo con CRC malo:", e, "| aplicado:", bad.applied, "| salio del modo:", bad.log[-1] == 0x30)
    try:
        Simulado(state=1).flash(img)
    except OSError as e:
        print("ensayo con fallo al aplicar:", e)
    for forbidden in(b"\x0a\x00\x22\x01" + bytes(8), b"\x06\x00\x36\x01" + bytes(3)):
        print("ensayo, orden prohibida rechazada:", not allowed(6, forbidden))


def status(dev):
    print("version:", dev.version().hex(" ")[:11])
    f = dev.request(0x08, BATTERY_GET, lambda f, s: len(f) >= 13 and f[2] == 8 and f[10] == 0x21)
    print("bateria, respuesta:", f[10:].hex(" ") if f else None)


def main():
    mode = sys.argv[1]
    if mode == "ensayo":
        return rehearse(sys.argv[2])
    L.allowed = allowed
    dev = Grabador()
    try:
        L.connected(dev)
        status(dev)
        if mode == "grabar":
            img = load(sys.argv[2])
            if dev.max_len() is None:
                raise SystemExit("los cascos no confirman el tamano de orden")
            dev.flash(img)
    finally:
        try:
            print("ruta devuelta al receptor:", dev.route(0))
        except OSError as e:
            print("no se pudo devolver la ruta:", e)


if __name__ == "__main__":
    main()
