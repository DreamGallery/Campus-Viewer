import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from index.audio_extract import extract_plan
from index.voice_bank import bank_ranges


def sample_bank():
    """Two HCA streams with four padding bytes each, plus AWB alignment."""
    awb = bytearray(244)
    struct.pack_into('<4sBBHIHHIIIII', awb, 0, b'AFS2', 2, 4, 4, 2, 32, 0, 0, 1, 36, 148, 244)
    for start in (64, 160):
        struct.pack_into('>4sHH4sIIHH4sH', awb, start, b'HCA\0', 0x300, 48, b'fmt\0',
                         (1 << 24) + 48000, 2, 128, 64, b'comp', 16)
    header = struct.pack('>4sIHHIIIHHI', b'@UTF', 45 + len(awb), 1, 29, 37, 45, 0, 1, 8, 1)
    return header + struct.pack('>BIII', 0x5b, 0, 0, len(awb)) + b'AwbFile\0' + awb


def metadata(n):
    return json.dumps({'sampleRate': 48000, 'numberOfSamples': 1856, 'channels': 1,
                       'streamInfo': {'index': n, 'total': 2, 'name': 'cue' + str(n)},
                       'encoding': 'CRI HCA'})


class VoiceBankTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bank = self.root / 'banks' / 'test.acb'
        self.bank.parent.mkdir()
        data = sample_bank()
        self.bank.write_bytes(data)
        self.plan = {'manifest_revision': 42, 'resources': [
            {'name': self.bank.name, 'size': len(data), 'md5': hashlib.md5(data).hexdigest()}]}
        self.decoder = self.root / 'vgmstream-cli'
        self.decoder.write_bytes(b'test')
        self.index = self.root / 'audio-files.json'

    def run_plan(self):
        return extract_plan(self.plan, self.root, self.decoder, workers=1)['results'][0]

    def test_range_alignment_md5_and_incremental_metadata_cache(self):
        with patch('index.audio_extract.subprocess.run') as probe:
            probe.return_value.stdout = metadata(1) + '\n' + metadata(2)
            self.assertEqual(self.run_plan()['status'], 'indexed')
            original = self.index.read_bytes()
            clips = json.loads(original)['clips']
            self.assertEqual([(c['offset'], c['length']) for c in clips], [(117, 80), (213, 80)])
            self.assertTrue(all(c['path'] == 'banks/test.acb' for c in clips))
            self.assertFalse((self.root / 'clips').exists())
            self.assertEqual(self.run_plan()['status'], 'cached')
            probe.assert_called_once()
            self.assertEqual(probe.call_args.args[0][1:-1], ['-m', '-I', '-S', '0'])
            self.bank.write_bytes(sample_bank()[:-1] + b'x')
            self.assertEqual(self.run_plan()['detail'], 'source_checksum_mismatch')
            self.assertEqual(self.index.read_bytes(), original)

    def test_old_per_clip_manifest_and_bad_checksum_trigger_reindex(self):
        manifest = self.root / 'bank-manifests/test.json'
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({'clips': [{'path': 'clips/test/0001.flac'}]}))
        with patch('index.audio_extract.subprocess.run') as probe:
            probe.return_value.stdout = metadata(1) + '\n' + metadata(2)
            self.assertEqual(self.run_plan()['status'], 'indexed')
            content = json.loads(manifest.read_text())
            content['metadata'][0]['streamInfo']['name'] = 'changed'
            manifest.write_text(json.dumps(content))
            self.assertEqual(self.run_plan()['status'], 'indexed')
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(json.loads(self.index.read_text())['clips'][0]['cue_name'], 'cue1')

    def test_corrupt_table_or_truncated_hca_rejected(self):
        for offset, value in ((53 + 24, 0), (53 + 28, 243), (53 + 32, 238)):
            data = bytearray(sample_bank())
            struct.pack_into('<I', data, offset, value)
            with self.assertRaises(ValueError):
                bank_ranges(data)

    def test_incomplete_or_mismatched_metadata_does_not_publish(self):
        with patch('index.audio_extract.subprocess.run') as probe:
            for output in (metadata(1), metadata(2) + '\n' + metadata(1),
                           metadata(1) + '\n' + metadata(2).replace('1856', '1857'),
                           metadata(1) + '\n' + metadata(2).replace('cue2', '')):
                probe.return_value.stdout = output
                self.assertEqual(self.run_plan()['status'], 'failed')
                self.assertFalse(self.index.exists())
                self.assertFalse((self.root / 'bank-manifests/test.json').exists())
