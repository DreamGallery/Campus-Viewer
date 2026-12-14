import assert from 'node:assert/strict';
import test from 'node:test';
import { decodeHca } from './hca';

// Synthetic mono HCA v2 with one silent 1,024-sample block, including CRCs.
// No game files or network access required.
function silence() {
  return Buffer.concat([
    Buffer.from('4843410002000030666d74000100bb800000000100800020' +
      '636f6d700040010f01002020000000006369706800005ad0', 'hex'),
    Buffer.from([0xff, 0xff]), Buffer.alloc(60), Buffer.from([0x80, 0xd5]),
  ]);
}

test('browser decoder trims encoder delay and padding and writes a mono PCM WAV', async () => {
  const audio = await decodeHca(silence());
  assert.equal(audio.type, 'audio/wav');
  const bytes = Buffer.from(await audio.arrayBuffer());
  assert.equal(bytes.toString('ascii', 0, 4), 'RIFF');
  assert.equal(bytes.toString('ascii', 8, 12), 'WAVE');
  assert.equal(bytes.readUInt16LE(22), 1);
  assert.equal(bytes.readUInt32LE(24), 48000);
  assert.equal(bytes.readUInt16LE(34), 16);
  const pcmBytes = (1024 - 128 - 32) * 2;
  assert.equal(bytes.readUInt32LE(40), pcmBytes);
  assert.deepEqual(bytes.subarray(44), Buffer.alloc(pcmBytes));
});

test('browser decoder rejects truncated or corrupt input and recovers for the next cue', async () => {
  const bad = silence();
  await assert.rejects(decodeHca(bad.subarray(0, -1)));
  bad[53] ^= 1;
  await assert.rejects(decodeHca(bad));
  await assert.rejects(decodeHca(new Uint8Array(4)));
  assert.ok((await decodeHca(silence())).size > 44);
});
