"""Compila barra_codec.exe a partir de una copia parcheada de freeswitch/libg7221 (LGPL-2.1).

Uso: python -I build.py <clon_de_libg7221> <carpeta_de_trabajo>
"""
import shutil
import subprocess
import sys
from pathlib import Path

SOURCES = "bitstream decoder encoder decoderf encoderf dct4 coef2sam sam2coef commonf huff_tab tables utilities".split()


def patch(path, old, new, times):
    text = path.read_text()
    if text.count(old) != times:
        sys.exit(f"{path.name}: esperaba {times} veces {old!r}, hay {text.count(old)}")
    path.write_text(text.replace(old, new))


def main(clone, work):
    here = Path(__file__).resolve().parent
    src = Path(work) / "src"
    shutil.copytree(Path(clone) / "src", src)
    (src / "config.h").write_text("")
    # 16 bandas usan los parametros de 16 kHz (la libreria solo reconoce 14 o 28)
    patch(src / "decoderf.c", "s->number_of_regions == NUMBER_OF_REGIONS", "s->number_of_regions <= 16", 1)
    patch(src / "encoderf.c", "number_of_regions == NUMBER_OF_REGIONS", "number_of_regions <= 16", 1)
    patch(src / "commonf.c", "number_of_regions == NUMBER_OF_REGIONS", "number_of_regions <= 16", 2)
    # contar tramas erroneas para poder verificar la decodificacion
    patch(src / "decoderf.c", "    if (*frame_error_flag)\n    {\n",
          "    if (*frame_error_flag)\n    {\n        extern int barra_frame_errors;\n        barra_frame_errors++;\n", 1)
    subprocess.run(["gcc", "-O2", "-static", "-DHAVE_CONFIG_H", "-I", str(src), "-I", str(src / "generated"), str(here / "barra_codec.c"),
                    *[str(src / f"{n}.c") for n in SOURCES], "-lm", "-o", str(here / "barra_codec.exe")], check=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
