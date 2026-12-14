"""Verify original ACB files and index embedded HCA ranges without decoding speech."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import time
import wave

from .io import atomic_write, canonical, digest
from .voice_bank import bank_ranges, valid_bank_path
from .parallel import map_bounded


def wav_metadata(path):
    with wave.open(str(path), 'rb') as file:
        return {'sample_rate': file.getframerate(), 'channels': file.getnchannels(),
                'sample_count': file.getnframes(), 'sample_width': file.getsampwidth()}


def file_digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def encode_flac(wav_path):
    """Verify decoded PCM during lossless encoding in the temporary extraction directory."""
    target = wav_path.with_suffix('.flac')
    temporary = target.with_name('.' + target.name + '.tmp')
    try:
        subprocess.run(['flac', '-8', '--verify', '--no-padding', '--silent', '--force',
                        '-o', str(temporary), str(wav_path)], check=True,
                       capture_output=True, timeout=600)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _stream_metadata(bank, decoder):
    result = subprocess.run([str(Path(decoder).resolve()), '-m', '-I', '-S', '0', str(bank)],
                            capture_output=True, text=True, timeout=600, check=True)
    return [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]


def _clips(bank, size, ranges, metadata):
    total = len(ranges)
    if len(metadata) != total:
        raise ValueError('incomplete_bank_metadata')
    clips = []
    for index, (info, row) in enumerate(zip(ranges, metadata), 1):
        stream = row.get('streamInfo') or {}
        if stream.get('total', 1) != total or stream.get('index', 1) != index:
            raise ValueError('unexpected_stream_order')
        if not isinstance(stream.get('name'), str) or not stream['name'].strip():
            raise ValueError('missing_stream_name')
        if (row['sampleRate'] != info['sample_rate'] or row['encoding'] != 'CRI HCA'
                or row.get('numberOfSamples', row.get('playSamples')) != info['sample_count']
                or row.get('channels', info['channels']) != info['channels']):
            raise ValueError('hca_metadata_mismatch')
        clips.append({'id': bank.stem + ':' + str(index), 'bank': bank.stem,
                      'cue_name': stream['name'], 'stream_index': index,
                      'path': 'banks/' + bank.name, 'bank_size': size, **info,
                      'duration_ms': round(info['sample_count'] * 1000 / info['sample_rate'], 3)})
    return clips


def decode_bank(item, companion, directory, decoder, decoder_sha256, wait_seconds=0):
    bank = Path(directory).resolve() / 'banks' / item['name']
    stem = bank.stem
    done_path = bank.parent.parent / 'bank-manifests' / (stem + '.json')
    result = {'bank': stem, 'status': 'failed'}
    try:
        if companion or not valid_bank_path('banks/' + item['name']):
            raise ValueError('unsupported_voice_bank')
        deadline = time.monotonic() + wait_seconds
        while not bank.is_file():
            if time.monotonic() >= deadline:
                raise ValueError('source_not_downloaded')
            time.sleep(1)
        data = bank.read_bytes()
        if len(data) != item['size'] or hashlib.md5(data).hexdigest() != item['md5'].lower():
            raise ValueError('source_checksum_mismatch')
        ranges = bank_ranges(data)
        identity = {'schema_version': '2.0.0', 'source_md5': item['md5'], 'decoder_sha256': decoder_sha256}
        if done_path.is_file():
            try:
                cached = json.loads(done_path.read_bytes())
                if (cached['identity'] == identity
                        and cached['checksum'] == digest(canonical(cached['metadata']).encode())):
                    clips = _clips(bank, len(data), ranges, cached['metadata'])
                    return {'bank': stem, 'status': 'cached', 'clips': clips}
            except (KeyError, TypeError, ValueError, AttributeError):
                pass  # Old or invalid cache. Rebuild only this bank.
        metadata = _stream_metadata(bank, decoder)
        clips = _clips(bank, len(data), ranges, metadata)
        atomic_write(done_path, {'identity': identity, 'metadata': metadata,
                                 'checksum': digest(canonical(metadata).encode())})
        return {'bank': stem, 'status': 'indexed', 'clips': clips}
    except (ValueError, OSError, KeyError, TypeError, AttributeError, struct.error,
            subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        return {**result, 'error': type(exc).__name__, 'detail': str(exc)[:200]}


def extract_plan(plan, directory, decoder, workers=6, wait_seconds=0):
    directory = Path(directory)
    decoder_sha256 = file_digest(decoder)
    resources = {r['name']: r for r in plan['resources']}
    banks = [r for r in plan['resources'] if r['name'].endswith('.acb')]
    results, clips = [], []

    def process(row):
        return decode_bank(row, resources.get(Path(row['name']).stem + '.awb'),
                           directory, decoder, decoder_sha256, wait_seconds)

    for result in map_bounded(process, banks, workers):
        records = result.pop('clips', [])
        clips.extend(records)
        results.append({**result, 'clips': len(records)})
        if len(results) % 500 == 0 or len(results) == len(banks):
            print(json.dumps({'completed': len(results), 'total': len(banks), 'clips': len(clips),
                              'statuses': dict(Counter(r['status'] for r in results))}), flush=True)
    report = {'manifest_revision': plan['manifest_revision'], 'decoder_sha256': decoder_sha256,
              'results': sorted(results, key=lambda r: r['bank'])}
    atomic_write(directory / 'extraction-report.json', report)
    # A failed run must not replace the last usable index with a partial list.
    if not any(r['status'] == 'failed' for r in results):
        atomic_write(directory / 'audio-files.json', {'schema_version': '2.0.0',
                     'manifest_revision': plan['manifest_revision'], 'decoder_sha256': decoder_sha256,
                     'source_md5': {r['name']: r['md5'] for r in banks},
                     'clips': sorted(clips, key=lambda r: r['id'])})
    return report


def main():
    parser = argparse.ArgumentParser(description='Index embedded HCA streams in the original voice banks')
    parser.add_argument('--directory', type=Path, default=Path('data/audio'))
    parser.add_argument('--decoder', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--wait-for-downloads', type=int, default=0, metavar='SECONDS')
    args = parser.parse_args()
    if not 1 <= args.workers <= 16:
        parser.error('--workers must be between 1 and 16')
    plan = json.loads((args.directory / 'download-plan.json').read_text())
    result = extract_plan(plan, args.directory, args.decoder, args.workers, args.wait_for_downloads)
    return int(any(r['status'] == 'failed' for r in result['results']))


if __name__ == '__main__':
    raise SystemExit(main())
