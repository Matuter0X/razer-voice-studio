"""Lector SOLO LECTURA de unos Barracuda X (2022) a traves del receptor 1532:0550.

No contiene ninguna orden de borrar, escribir, actualizar ni reiniciar: todo envio pasa por `allowed()`.
Uso: python -I lector.py sonda | volcar <salida.bin>
"""
import ctypes as C
import hashlib
import struct
import sys
import time
from ctypes import wintypes as W

REPORT = 64
FLASH_SIZE = 0x100000
CHUNK = 240


def allowed(group, body):
    """Lista cerrada de ordenes que este programa puede enviar."""
    if group == 0x0E:  # ruta: hacia los cascos (01) o de vuelta al receptor (00)
        return body in (b"\x02\xe1\x00", b"\x02\xe1\x01")
    if group == 0x08:  # GET de version
        return body == b"\x03\x02\x00\x00"
    if group == 0x06:
        if body == b"\x0d\x00\x25\x34\x12\x5a\x5a" + struct.pack("<II", 1, CHUNK):  # tamano maximo de lectura
            return True
        if body == b"\x01\x00\x24":  # recoger el resultado
            return True
        if len(body) == 12 and body[:4] == b"\x0a\x00\x23\x01":  # leer memoria (23); escribir seria 22
            addr, count = struct.unpack("<II", body[4:])
            return addr % 4 == 0 and count % 4 == 0 and 0 < count <= CHUNK and addr + count <= FLASH_SIZE
    return False


# ---- HID de Windows ----
k32 = C.WinDLL("kernel32", use_last_error=True)
hid = C.WinDLL("hid", use_last_error=True)
cfg = C.WinDLL("cfgmgr32")


class GUID(C.Structure):
    _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", C.c_ubyte * 8)]


class OVERLAPPED(C.Structure):
    _fields_ = [("i", C.c_void_p), ("ih", C.c_void_p), ("off", W.DWORD), ("offh", W.DWORD), ("event", W.HANDLE)]


k32.CreateFileW.restype = W.HANDLE
k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
k32.CreateEventW.restype = W.HANDLE
k32.ReadFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]
k32.WriteFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]
k32.GetOverlappedResult.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, W.BOOL]
k32.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
k32.CancelIo.argtypes = [W.HANDLE]
k32.ResetEvent.argtypes = [W.HANDLE]
hid.HidD_GetInputReport.argtypes = [W.HANDLE, C.c_void_p, W.ULONG]


def find_path():
    """Interfaz HID del fabricante (col02) del receptor 1532:0550."""
    guid = GUID()
    hid.HidD_GetHidGuid(C.byref(guid))
    size = W.ULONG()
    cfg.CM_Get_Device_Interface_List_SizeW(C.byref(size), C.byref(guid), None, 0)
    buf = C.create_unicode_buffer(size.value)
    cfg.CM_Get_Device_Interface_ListW(C.byref(guid), None, buf, size, 0)
    for path in C.wstring_at(buf, size.value).split("\0"):
        low = path.lower()
        if "vid_1532&pid_0550&mi_03&col02" in low:
            return path
    raise SystemExit("No encuentro el receptor 1532:0550")


class Dongle:
    def __init__(self):
        self.h = k32.CreateFileW(find_path(), 0xC0000000, 3, None, 3, 0x40000000, None)
        if self.h == W.HANDLE(-1).value:
            raise OSError(C.get_last_error(), "no se pudo abrir el receptor")
        self.rev, self.wev = k32.CreateEventW(None, True, False, None), k32.CreateEventW(None, True, False, None)
        self.pending = None
        self.stream = b""
        self.seq = 0
        self.trace = False

    def write(self, report):
        ov = OVERLAPPED(event=self.wev)
        k32.ResetEvent(self.wev)
        buf = C.create_string_buffer(bytes(report), REPORT)
        done = W.DWORD()
        if not k32.WriteFile(self.h, buf, REPORT, None, C.byref(ov)) and C.get_last_error() != 997:
            raise OSError(C.get_last_error(), "fallo al escribir el informe HID")
        if k32.WaitForSingleObject(self.wev, 2000) != 0:
            k32.CancelIo(self.h)
            raise OSError("el receptor no acepta el informe")
        k32.GetOverlappedResult(self.h, C.byref(ov), C.byref(done), False)

    def read(self, timeout_ms):
        if self.pending is None:
            buf, ov, done = C.create_string_buffer(REPORT), OVERLAPPED(event=self.rev), W.DWORD()
            k32.ResetEvent(self.rev)
            if not k32.ReadFile(self.h, buf, REPORT, None, C.byref(ov)) and C.get_last_error() != 997:
                raise OSError(C.get_last_error(), "fallo al leer el informe HID")
            self.pending = (buf, ov, done)
        if k32.WaitForSingleObject(self.rev, int(timeout_ms)) != 0:
            return b""
        buf, ov, done = self.pending
        self.pending = None
        k32.GetOverlappedResult(self.h, C.byref(ov), C.byref(done), False)
        return buf.raw[: done.value]

    def frames(self, timeout_ms):
        r = self.read(timeout_ms)
        if len(r) >= 2 and r[0] == 0x02:
            self.stream += r[2:2 + r[1]]
        out = []
        while True:
            start = self.stream.find(b"\x50\x49")
            if start < 0:
                self.stream = self.stream[-1:] if self.stream.endswith(b"\x50") else b""
                return out
            self.stream = self.stream[start:]
            if len(self.stream) < 10:
                return out
            end = 10 + struct.unpack_from("<H", self.stream, 8)[0]
            if len(self.stream) < end:
                return out
            out.append(self.stream[:end])
            self.stream = self.stream[end:]

    def send(self, group, body):
        """Envia 50 41 grupo seq cuerpo con el encapsulado YS-Tech (CRC-16/XMODEM). Devuelve seq."""
        if not allowed(group, body):
            raise PermissionError(f"orden no permitida: grupo {group:02x} {body.hex()}")
        self.seq = self.seq % 127 + 1
        payload = bytes([0x50, 0x41, group, self.seq]) + body
        report = bytearray(REPORT)
        report[0:3] = (0x02, 0x80, len(payload))
        report[5:5 + len(payload)] = payload
        crc = 0
        for b in report:
            crc ^= b << 8
            for _ in range(8):
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        report[3], report[4] = crc & 0xFF, crc >> 8
        if self.trace:
            print("  >", payload.hex(" "))
        for attempt in range(8):
            if attempt:
                time.sleep(0.03)
            self.write(report)
            status = C.create_string_buffer(REPORT)
            status[0] = b"\x02"
            if not hid.HidD_GetInputReport(self.h, status, REPORT):
                raise OSError(C.get_last_error(), "sin confirmacion del puente")
            if status.raw[1:2] == b"O":
                return self.seq
            if status.raw[1:2] != b"F":
                break
        raise OSError(f"el puente rechaza la orden ({status.raw[:2].hex()})")

    def request(self, group, body, matches, timeout=2.0):
        seq = self.send(group, body)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for f in self.frames(max(1, (end - time.monotonic()) * 1000)):
                if self.trace:
                    print("  <", f.hex(" "))
                if matches(f, seq):
                    return f
        return None

    # ---- operaciones ----
    def route(self, to_headset):
        f = self.request(0x0E, bytes([2, 0xE1, to_headset]), lambda f, s: len(f) >= 13 and f[10] == 0x0E and f[11] == 0x80 | s)
        return f is not None and f[12] == 0

    def version(self):
        f = self.request(0x08, b"\x03\x02\x00\x00", lambda f, s: len(f) >= 13 and f[2] == 8 and f[10] == 2 and f[11] == 1)
        return f[13:13 + f[12]] if f else None

    def max_len(self):
        body = b"\x0d\x00\x25\x34\x12\x5a\x5a" + struct.pack("<II", 1, CHUNK)
        return self.request(0x06, body, lambda f, s: len(f) >= 13 and f[10] == 6 and f[11] == 0x80 | s)

    def read_block(self, addr, count):
        """Orden de lectura, confirmacion, y recogida del resultado."""
        ack = self.request(0x06, b"\x0a\x00\x23\x01" + struct.pack("<II", addr, count),
                           lambda f, s: len(f) >= 13 and f[10] == 6 and f[11] == 0x80 | s)
        if ack is None or ack[12] != 0:
            return None
        # el resultado llega como confirmacion de la segunda orden: 06, seq|80, estado y los datos
        data = self.request(0x06, b"\x01\x00\x24",
                            lambda f, s: len(f) == 13 + count and f[10] == 6 and f[11] == 0x80 | s and f[12] == 0)
        return data[13:] if data else None


def connected(dev):
    if not dev.route(1):
        raise SystemExit("Los cascos no responden. Enciendelos, en modo 2,4 GHz, y vuelve a probar.")


def probe():
    dev = Dongle()
    dev.trace = True
    try:
        connected(dev)
        v = dev.version()
        print("version:", v.hex(" ") if v else None)
        print("max_len:", dev.max_len() is not None)
        for addr in (0x1020, 0x7A020):
            block = dev.read_block(addr, 16)
            print(f"bloque {addr:#x}:", block)
    finally:
        print("ruta devuelta al receptor:", dev.route(0))


def dump(out):
    dev = Dongle()
    try:
        connected(dev)
        print("version:", dev.version().hex(" "), flush=True)
        dev.max_len()
        data = bytearray()
        start, retries = time.monotonic(), 0
        while len(data) < FLASH_SIZE:
            count = min(CHUNK, FLASH_SIZE - len(data))
            block = dev.read_block(len(data), count)
            if block is None:
                retries += 1
                if retries > 40:
                    raise SystemExit(f"demasiados fallos en {len(data):#x}")
                time.sleep(0.2)
                continue
            data += block
            if len(data) % (CHUNK * 256) == 0:
                print(f"{len(data) * 100 // FLASH_SIZE}% {time.monotonic() - start:.0f}s reintentos={retries}", flush=True)
        with open(out, "xb") as f:
            f.write(data)
        print("sha256:", hashlib.sha256(data).hexdigest(), "reintentos:", retries)
    finally:
        print("ruta devuelta al receptor:", dev.route(0))


if __name__ == "__main__":
    if sys.argv[1] == "sonda":
        probe()
    elif sys.argv[1] == "volcar":
        dump(sys.argv[2])
