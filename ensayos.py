"""Ensaya el motor con cascos simulados. No toca el USB."""
import array
import json
import math
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import motor  # noqa: E402

tone = ROOT / "prueba.wav"
with wave.open(str(tone), "wb") as w:  # 1,2 s a 700 Hz
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(16000)
    w.writeframes(array.array("h", (int(9000 * math.sin(2 * math.pi * 700 * i / 16000)) for i in range(19200))).tobytes())


def run(*args):
    r = subprocess.run([sys.executable, "-I", "-u", "-X", "utf8", str(ROOT / "motor.py"), *args, "--ensayo"],
                       capture_output=True, encoding="utf-8", timeout=170)
    if r.returncode:
        print(r.stderr[-1500:])
    return [json.loads(line) for line in r.stdout.splitlines()]


def show(name, good, detail):
    print("PASA" if good else "FALLA", name, "|", detail)


# un sonido cada vez, sin perder los ya cambiados
base = motor.original()
first = motor.build(base, "bateria", str(tone))
second = motor.build(first, "encendido", str(tone))
factory, a, b = motor.M.read_clips(base), motor.M.read_clips(first), motor.M.read_clips(second)
show("encendido conserva la bateria", b[12] == a[12] != factory[12] and b[16] != factory[16],
     [i for i in range(22) if b[i] != factory[i]])
third = motor.build(second, "bateria", "original")
show("restaurar uno conserva el otro", [i for i, c in enumerate(motor.M.read_clips(third)) if c != factory[i]] == [16],
     "solo queda el 16")
show("restaurar todo", motor.build(second, "todo", "original") == base, "igual a la copia")

for fault, ok, danger in ((None, True, False), ("crc", False, False), ("estado", False, True),
                          ("relectura", False, True), ("danada", False, True)):
    end = run("grabar", "apagado", str(tone), *(["--fallo", fault] if fault else []))[-1]
    show(fault or "correcto", end["ok"] == ok and end["peligro"] == danger, end["texto"])
end = run("grabar", "todo", "original", "--fallo", "danada-bateria")[-1]
show("restaurar todo, danada y con 10 %", end["ok"], end["texto"])
