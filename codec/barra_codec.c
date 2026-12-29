/* Codec de los avisos del Barracuda X: G.722.1 a 24 kbit/s, 16 kHz mono, con 16 bandas en vez de 14.
 * Uso: barra_codec d tramas.bin audio.pcm | barra_codec e audio.pcm tramas.bin
 * "tramas.bin" son las tramas de 60 (o 48) bytes tal como van en la imagen, sin la cabecera de 6 bytes. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "g722_1/g722_1.h"

#define REGIONS 16
#define MAX_FRAME_BYTES 60
static int frame_bytes = MAX_FRAME_BYTES;
#define SAMPLES 320

int barra_frame_errors = 0; /* lo incrementa el decodificador parcheado */

/* Los cascos guardan el flujo de bits en palabras de 24 bits little-endian: se invierte cada terna. */
static void swap24(uint8_t *p)
{
    for (int i = 0; i + 2 < frame_bytes; i += 3) {
        uint8_t t = p[i];
        p[i] = p[i + 2];
        p[i + 2] = t;
    }
}

int main(int argc, char **argv)
{
    if (argc != 4 && argc != 5) return 2;
    if (argc == 5) frame_bytes = atoi(argv[4]);
    if (frame_bytes != 48 && frame_bytes != 60) return 2;
    FILE *in = fopen(argv[2], "rb"), *out = fopen(argv[3], "wb");
    if (!in || !out) return 1;
    uint8_t frame[MAX_FRAME_BYTES];
    int16_t pcm[SAMPLES];
    int frames = 0;
    if (argv[1][0] == 'd') {
        g722_1_decode_state_t *s = g722_1_decode_init(NULL, 24000, 16000);
        s->number_of_regions = REGIONS;
        s->number_of_bits_per_frame = frame_bytes * 8;
        while (fread(frame, 1, frame_bytes, in) == (size_t)frame_bytes) {
            swap24(frame);
            g722_1_decode(s, pcm, frame, frame_bytes);
            fwrite(pcm, sizeof(int16_t), SAMPLES, out);
            frames++;
        }
    } else {
        g722_1_encode_state_t *s = g722_1_encode_init(NULL, 24000, 16000);
        s->number_of_regions = REGIONS;
        s->number_of_bits_per_frame = frame_bytes * 8;
        s->bytes_per_frame = frame_bytes;
        size_t n;
        while ((n = fread(pcm, sizeof(int16_t), SAMPLES, in)) > 0) {
            memset(pcm + n, 0, (SAMPLES - n) * sizeof(int16_t));
            g722_1_encode(s, frame, pcm, SAMPLES);
            swap24(frame);
            fwrite(frame, 1, frame_bytes, out);
            frames++;
        }
    }
    fclose(out);
    printf("%d %d\n", frames, barra_frame_errors);
    return 0;
}
