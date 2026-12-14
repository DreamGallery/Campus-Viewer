// Single-use instance. Input and output are released with the WebAssembly instance.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "clhca.h"

void *reserve(unsigned size) {
    return size >= 32 && size <= 16 * 1024 * 1024 ? malloc(size) : NULL;
}

uint32_t *decode(uint8_t *data, unsigned size) {
    int header = clHCA_isOurFile(data, size);
    if (header < 32 || (unsigned)header > size) return NULL;
    clHCA *decoder = clHCA_new();
    clHCA_stInfo info;
    if (!decoder || clHCA_DecodeHeader(decoder, data, header) < 0 ||
        clHCA_getInfo(decoder, &info) < 0 || info.encryptionEnabled ||
        info.headerSize != (unsigned)header || info.samplesPerBlock != 1024 ||
        info.blockSize < 8 || (uint64_t)info.blockCount * info.blockSize != size - header ||
        info.channelCount < 1 || info.channelCount > 2 ||
        info.samplingRate < 8000 || info.samplingRate > 192000) return NULL;

    // Validate in 64 bits before allocating PCM or indexing a block.
    uint64_t samples = (uint64_t)info.blockCount * 1024 - info.encoderDelay - info.encoderPadding;
    if (!samples || samples > 16 * 1024 * 1024 / info.channelCount) return NULL;
    unsigned stride = 2 * info.channelCount;
    unsigned length = samples * stride;
    uint32_t *wav = malloc(44 + length);
    if (!wav) return NULL;
    // RIFF/WAVE, PCM16. WebAssembly memory is little endian.
    const uint32_t fields[] = {0x46464952, 36 + length, 0x45564157, 0x20746d66, 16,
        1 | (info.channelCount << 16), info.samplingRate, info.samplingRate * stride,
        stride | (16 << 16), 0x61746164, length};
    memcpy(wav, fields, sizeof(fields));
    uint8_t *out = (uint8_t *)(wav + 11);
    short pcm[1024 * 2];
    unsigned skip = info.encoderDelay;
    unsigned left = samples;
    for (unsigned i = 0; i < info.blockCount; i++) {
        if (clHCA_DecodeBlock(decoder, data + header + i * info.blockSize, info.blockSize) < 0)
            return NULL;
        if (skip >= 1024) { skip -= 1024; continue; }
        clHCA_ReadSamples16(decoder, pcm);
        unsigned count = left < 1024 - skip ? left : 1024 - skip;
        memcpy(out, pcm + skip * info.channelCount, count * stride);
        out += count * stride;
        left -= count;
        skip = 0;
    }
    return left ? NULL : wav;
}
