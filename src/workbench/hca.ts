import wasmUrl from './hca.wasm?url';

type Decoder = {
  memory: WebAssembly.Memory;
  _initialize(): void;
  reserve(size: number): number;
  decode(address: number, size: number): number;
};

let compiled: Promise<WebAssembly.Module> | undefined;

async function compile() {
  const response = await fetch(wasmUrl);
  if (!response.ok) throw new Error('语音解码器加载失败');
  return WebAssembly.compile(await response.arrayBuffer());
}

// Compile once, isolate each cue's memory and decoder state. No persistent PCM files.
export async function decodeHca(bytes: Uint8Array): Promise<Blob> {
  const module = await (compiled ??= compile().catch(error => {
    compiled = undefined;
    throw error;
  }));
  const instance = await WebAssembly.instantiate(module, {
    wasi_snapshot_preview1: {
      random_get(pointer: number, size: number) {
        crypto.getRandomValues(new Uint8Array(decoder.memory.buffer, pointer, size));
        return 0;
      },
    },
  });
  const decoder = instance.exports as unknown as Decoder;
  decoder._initialize();
  const input = decoder.reserve(bytes.length);
  if (!input) throw new Error('无效的语音片段长度');
  new Uint8Array(decoder.memory.buffer, input, bytes.length).set(bytes);
  const wav = decoder.decode(input, bytes.length);
  if (!wav) throw new Error('无法解码此语音片段');
  const buffer = decoder.memory.buffer;
  const length = new DataView(buffer).getUint32(wav + 40, true);
  return new Blob([new Uint8Array(buffer, wav, 44 + length)], { type: 'audio/wav' });
}
