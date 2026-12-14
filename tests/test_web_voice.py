import json
import tempfile
import unittest
from pathlib import Path
from index.web_voice import chapter_voices

class WebVoiceTest(unittest.TestCase):
    def test_only_verified_explicit_links_and_safe_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            one = {'status': 'verified', 'audio_path': 'banks/bank.acb', 'voice_ref': 'v1',
                   'offset': 128, 'length': 100, 'bank_size': 1024}
            data = {'sources': {'csv_sha256': 'abc'}, 'voice_events': [{'id': 'v1', 'audio_variants': [
                one, one, dict(one, offset=256, voice_ref='v2'),
                dict(one, offset=-1), dict(one, length=0), dict(one, offset=1000),
                dict(one, status='unverified'), dict(one, audio_path=None),
                dict(one, audio_path='banks/../bad.acb'), dict(one, audio_path='clips/bad.wav')]}], 'lines': [
                {'csv_match_status': 'matched', 'audio_status': 'linked', 'voice_event_ids': ['v1'], 'csv_record_index': 1, 'text': 'hi', 'speaker': 'A'},
                {'csv_match_status': 'matched', 'audio_status': 'context_audio_only', 'voice_event_ids': ['v1']}]}
            (root/'sample.json').write_text(json.dumps(data))
            result = chapter_voices(root, {'path':'sample.json'})
            self.assertEqual(result['source_sha256'], 'abc')
            self.assertEqual(len(result['lines']), 1)
            self.assertEqual(result['lines'][0]['clips'], [
                {'url': '/audio/bank.acb', 'label': 'v1', 'offset': 128, 'length': 100, 'bank_size': 1024},
                {'url': '/audio/bank.acb', 'label': 'v2', 'offset': 256, 'length': 100, 'bank_size': 1024}])
    def test_missing_index_is_empty(self):
        self.assertEqual(chapter_voices(Path('.'), None)['lines'], [])
