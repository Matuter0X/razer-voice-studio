"""Lee y reconstruye la imagen de voz (AWDC) de unos Barracuda X. Solo trabaja con archivos.

Cabecera de 0x40 bytes; detras, el cuerpo. Longitud del cuerpo en 0x28; CRC-32/MPEG-2 (16 bits bajos) de la
cabecera [0x10:0x40] en 0x0E y del cuerpo en 0x2E. El cuerpo empieza con un indice de bloques
(u8 id, u24 longitud, u32 posicion relativa a 0x40). Los eventos asocian cada aviso con un clip.

Uso: python -I imagen.py <copia_de_la_memoria.bin>   (autoprueba sobre tu propia imagen)
"""
import struct
import sys
from pathlib import Path

AUDIO_FLASH, AUDIO_END = 0x7A000, 0x96000  # region AUDIO_DATA de la memoria de los cascos
LOW_BATTERY_EVENT = 0x30
BODY = 0x40


def crc16(data):
    """16 bits bajos de CRC-32/MPEG-2."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc & 0xFFFF


def from_flash(flash):
    region = flash[AUDIO_FLASH:AUDIO_END]
    img = region[: BODY + struct.unpack_from("<I", region, 0x28)[0]]
    if img[:4] != b"AWDC" or crc16(img[0x10:BODY]) != struct.unpack_from("<H", img, 0x0E)[0] \
            or crc16(img[BODY:]) != struct.unpack_from("<H", img, 0x2E)[0]:
        raise ValueError("la imagen de voz no supera sus comprobaciones")
    return img


def blocks(img):
    """[(posicion_de_la_entrada, id, longitud, inicio_absoluto)]"""
    count = img[BODY + 2]
    out = []
    for i in range(count):
        at = BODY + 4 + 8 * i
        word, off = struct.unpack_from("<II", img, at)
        out.append((at, word & 0xFF, word >> 8, BODY + off))
    return out


def audio_block(img):
    for at, _, length, start in blocks(img):
        if img[start:start + 2] == b"\x01\x00" and img[start + 3] == 0xFF \
                and struct.unpack_from("<I", img, start + 4)[0] == 4 + 8 * img[start + 2]:
            return at, start, length
    raise ValueError("no encuentro el bloque de audio")


def read_clips(img):
    _, start, _ = audio_block(img)
    clips = []
    for i in range(img[start + 2]):
        off, size = struct.unpack_from("<II", img, start + 4 + 8 * i)
        clips.append(img[start + off:start + off + size])
    return clips


def clip_for_event(img, event):
    for _, _, length, start in blocks(img):
        if img[start:start + 4] == b"\x01\x00\x11\xff":
            for i in range(start + 4, start + length, 2):
                if img[i] == event:
                    return img[i + 1] & 0x7F
    raise ValueError(f"evento {event:#x} no encontrado")


def build(img, clips):
    """Imagen nueva con esos clips; todo lo demas se conserva."""
    entry, start, old_length = audio_block(img)
    if len(clips) != img[start + 2]:
        raise ValueError("el numero de clips no puede cambiar")
    offset, index, data = 4 + 8 * len(clips), b"", b""
    for clip in clips:  # en esta imagen van pegados, sin relleno, y los repetidos se guardan dos veces
        index += struct.pack("<II", offset, len(clip))
        data += clip
        offset += len(clip)
    audio = img[start:start + 4] + index + data
    delta = len(audio) - old_length
    out = bytearray(img[:start] + audio + img[start + old_length:])
    struct.pack_into("<I", out, entry, out[entry] | len(audio) << 8)
    for at, _, _, block_start in blocks(img):
        if block_start > start:
            struct.pack_into("<I", out, at + 4, block_start - BODY + delta)
    struct.pack_into("<I", out, 0x28, len(out) - BODY)
    struct.pack_into("<H", out, 0x2E, crc16(out[BODY:]))
    struct.pack_into("<H", out, 0x0E, crc16(out[0x10:BODY]))
    if len(out) > AUDIO_END - AUDIO_FLASH:
        raise ValueError(f"no cabe: sobran {len(out) - (AUDIO_END - AUDIO_FLASH)} bytes")
    return bytes(out)


def selftest(flash_path):
    img = from_flash(Path(flash_path).read_bytes())
    clips = read_clips(img)
    target = clip_for_event(img, LOW_BATTERY_EVENT)
    print(f"tu imagen: {len(img)} bytes, {len(clips)} clips, Low Battery = clip {target}")
    print("reconstruida sin cambios identica:", build(img, clips) == img)
    longest = max(clips, key=len)
    changed = list(clips)
    changed[target] = longest
    new = build(img, changed)
    ok = read_clips(new) == changed and from_flash(bytes(AUDIO_FLASH) + new) == new \
        and [new[s:s + n] for _, i, n, s in blocks(new) if i in (0x1E, 0x1F, 0x20)] == [b"en", b"zh", b"en"]
    print(f"con el clip sustituido por uno mas largo ({len(new)} bytes) sigue coherente:", ok)
    free = AUDIO_END - AUDIO_FLASH - len(img)
    print(f"espacio libre: {free} bytes, unos {free / 3000:.0f} s de audio")


if __name__ == "__main__":
    selftest(sys.argv[1])
