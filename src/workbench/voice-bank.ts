import type { VoiceClip } from '../catalog';

type BankClip = Extract<VoiceClip, { offset: number }>;
type Decode = (bytes: Uint8Array) => Promise<Blob>;
const maxClipBytes = 16 * 1024 * 1024;
const maxBankFallback = 64 * 1024 * 1024;
const recent = new Map<string, Blob>();
let cachedBytes = 0;

function remember(key: string, blob: Blob) {
  if (blob.size > maxClipBytes) return;
  cachedBytes -= recent.get(key)?.size ?? 0;
  recent.delete(key);
  recent.set(key, blob);
  cachedBytes += blob.size;
  while (recent.size > 16 || cachedBytes > maxClipBytes) {
    const [oldest, item] = recent.entries().next().value!;
    recent.delete(oldest);
    cachedBytes -= item.size;
  }
}

async function requestRange(url: string, span: string, signal: AbortSignal) {
  const options = { headers: { Range: 'bytes=' + span }, signal };
  // A custom domain may allow the fetch but hide Content-Range. Only the
  // immutable voice key is valid for a same-origin retry through the Worker.
  const fallback = url.startsWith('https://')
    ? new URL(url).pathname.match(/\/media\/[a-f0-9]{64}\/voice(?:-large)?\.acb$/)?.[0]
    : undefined;
  let response: Response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    if (!fallback || signal.aborted || !(error instanceof TypeError)) throw error;
    return fetch(fallback, options);
  }
  if (fallback && response.status === 206 && !response.headers.has('Content-Range')) {
    await response.body?.cancel();
    signal.throwIfAborted();
    return fetch(fallback, options);
  }
  return response;
}

async function readSlice({ url, offset, length, bank_size }: BankClip, signal: AbortSignal) {
  const end = offset + length;
  const span = offset + '-' + (end - 1);
  const response = await requestRange(url, span, signal);
  const partial = response.status === 206;
  const expected = partial ? length : bank_size;
  const range = response.headers.get('Content-Range');
  if (
    (!partial && response.status !== 200) ||
    expected > maxBankFallback ||
    range !== (partial ? 'bytes ' + span + '/' + bank_size : null) ||
    (response.headers.has('Content-Length') && Number(response.headers.get('Content-Length')) !== expected)
  ) {
    await response.body?.cancel();
    throw Error('Unexpected voice range');
  }
  // A CDN may ignore Range and send the complete bank. Retain only this cue.
  const reader = response.body?.getReader();
  if (!reader) throw Error('Missing voice body');
  const bytes = new Uint8Array(length);
  const start = partial ? 0 : offset;
  let read = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const next = read + value.length;
    if (next > expected) {
      await reader.cancel();
      throw Error('Oversized voice body');
    }
    const left = Math.max(start, read);
    const right = Math.min(start + length, next);
    if (left < right) bytes.set(value.subarray(left - read, right - read), left - start);
    read = next;
  }
  if (read !== expected) throw Error('Truncated voice body');
  return bytes;
}

async function decodeSlice(clip: BankClip, signal: AbortSignal, decode: Decode) {
  const { url, offset, length, bank_size } = clip;
  if (![offset, length, bank_size].every(Number.isSafeInteger) ||
      offset < 1 || length < 1 || length > maxClipBytes || offset > bank_size - length) {
    throw Error('Invalid voice index');
  }
  signal.throwIfAborted();
  const key = JSON.stringify([url, offset, length, bank_size]);
  const hit = recent.get(key);
  if (hit) {
    remember(key, hit);
    return hit;
  }
  const bytes = await readSlice(clip, signal);
  signal.throwIfAborted();
  const blob = await decode(bytes);
  signal.throwIfAborted();
  remember(key, blob);
  return blob;
}

// Older snapshots contain playable URLs. Never pass an incomplete bank reference to <audio>.
export function voiceSource(clip: VoiceClip, signal: AbortSignal, decode: Decode): string | Promise<Blob> {
  if (clip.offset !== undefined) return decodeSlice(clip, signal, decode);
  if (clip.length !== undefined || clip.bank_size !== undefined || /\.(acb|awb)(?:$|[?#])/i.test(clip.url)) {
    throw Error('Incomplete voice index');
  }
  return clip.url;
}
