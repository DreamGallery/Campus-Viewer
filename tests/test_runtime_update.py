import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from index.runtime_update import publish, update, input_signature


class RuntimeTestCase(unittest.TestCase):
    def setUp(self):
        self.profile_sync = self.enterContext(patch('index.runtime_update.sync_profiles', return_value={}))


class RuntimeUpdateTests(RuntimeTestCase):
    def fixture(self, root):
        cache, repos = root / 'cache', root / 'repos'
        for path in ['web/catalog/manifest.json', 'audio/banks/bank.acb']:
            p = cache / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('old')
        for path in ['story/CSV/a.csv', 'adv/Resource/a.txt']:
            p = repos / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text('source')
        (cache / 'audio/download-plan.json').write_text(json.dumps({'resources':[{'name':'bank.acb','size':3}]}))
        (cache / 'audio/banks/stale.acb').write_bytes(b'old')
        return cache, repos

    def test_publish_is_atomic_and_cache_replacements_do_not_modify_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); cache, repos = self.fixture(root)
            (cache / 'audio/banks/bank.acb').chmod(0o600)
            first = publish(root, cache, repos)
            self.assertEqual((root / 'current/audio/bank.acb').stat().st_mode & 0o777, 0o644)
            p = cache / 'audio/banks/bank.acb'; temp = p.with_suffix('.new'); temp.write_text('new'); os.replace(temp, p)
            self.assertEqual((root / 'current/audio/bank.acb').read_text(), 'old')
            self.assertFalse((root / 'current/audio/stale.acb').exists())
            second = publish(root, cache, repos)
            self.assertNotEqual(first, second)
            self.assertEqual((root / 'current/audio/bank.acb').read_text(), 'new')
            self.assertTrue((root / 'releases' / first).exists())

    def test_failed_publish_preserves_current_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); cache, repos = self.fixture(root); first = publish(root, cache, repos)
            with patch('index.runtime_update.shutil.copytree', side_effect=OSError('disk full')):
                with self.assertRaises(OSError): publish(root, cache, repos)
            self.assertEqual((root / 'current').resolve().name, first)

    def test_first_failure_records_safe_status_without_publishing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch('index.runtime_update.sync_repo', side_effect=RuntimeError('secret')), \
                 patch('index.runtime_update.prune_local_releases') as prune:
                self.assertFalse(update(root))
                prune.assert_not_called()
            status = json.loads((root / 'status.json').read_text())
            self.assertEqual(status['state'], 'error'); self.assertNotIn('secret', status['error'])
            self.assertFalse((root / 'current').exists())

    def test_invalid_status_does_not_break_scheduled_updates(self):
        for raw in (b'{', b'[]', b'\xff'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / 'status.json').write_bytes(raw)
                with patch('index.runtime_update.sync_repo', side_effect=RuntimeError('network')) as sync:
                    self.assertFalse(update(root))
                    sync.assert_called_once()
                self.assertEqual(json.loads((root / 'status.json').read_text())['state'], 'error')

    def test_lock_does_not_start_second_update(self):
        import fcntl
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with (root / 'update.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch('index.runtime_update.sync_repo') as sync:
                    self.assertFalse(update(root)); sync.assert_not_called()

    def test_unchanged_inputs_skip_build_and_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); saved=root/'releases/20261015T010000Z-00000001'; saved.mkdir(parents=True)
            old=root/'releases/20261014T010000Z-00000001'; old.mkdir()
            (saved/'update-inputs.json').write_text('{"signature":"same"}')
            (root/'current').symlink_to(saved)
            with patch.dict(os.environ, {'CAMPUS_LOCAL_RELEASES_KEEP': '1'}), patch('index.runtime_update.fetch_masterdata',return_value=(Path('/fake-master'),{'version':'test'})), patch('index.runtime_update.sync_repo'), patch('index.runtime_update.fetch_manifest',return_value={'revision':62}), patch('index.runtime_update.input_signature',return_value='same'), patch('index.runtime_update.command') as command, patch('index.runtime_update.publish') as pub:
                self.assertTrue(update(root));command.assert_not_called();pub.assert_not_called()
                self.profile_sync.assert_called_once_with(Path('/fake-master'), root / 'cache/official-profiles.json')
            self.assertEqual(json.loads((root/'status.json').read_text())['state'],'ready')
            self.assertFalse(old.exists())
            self.assertTrue(saved.exists())

    def test_successful_publish_cleans_old_release_but_failed_publish_keeps_it(self):
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as folder, \
                 patch.dict(os.environ, {'CAMPUS_LOCAL_RELEASES_KEEP': '1'}, clear=True):
                root = Path(folder)
                cache, repos = self.fixture(root)
                first = publish(root, cache, repos)
                def publish_result(root, cache, repos, manifest, inputs):
                    if failed:
                        raise OSError('upload failed')
                    return publish(root, cache, repos, inputs=inputs)
                with patch('index.runtime_update.sync_repo'), \
                     patch('index.runtime_update.fetch_masterdata', return_value=(root / 'master', {})), \
                     patch('index.runtime_update.fetch_manifest', return_value={'revision': 70}), \
                     patch('index.runtime_update.input_signature', return_value='new'), \
                     patch('index.runtime_update.command'), \
                     patch('index.runtime_update.publish', side_effect=publish_result):
                    self.assertEqual(update(root), not failed)
                self.assertEqual((root / 'releases' / first).exists(), failed)
                self.assertEqual((root / 'current').resolve().name == first, failed)
                self.assertTrue((root / 'current/story/CSV/a.csv').is_file())

    def test_invalid_retention_stops_before_sync(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.dict(os.environ, {'CAMPUS_LOCAL_RELEASES_KEEP': '-1'}), \
             patch('index.runtime_update.sync_repo') as sync:
            self.assertFalse(update(Path(folder)))
            sync.assert_not_called()

    def test_retention_change_does_not_rebuild_resources(self):
        with patch('index.runtime_update.subprocess.check_output', return_value=b'commit'), \
             patch.dict(os.environ, {}, clear=True):
            before = input_signature(Path('/fake'), {'revision': 70})
            os.environ['CAMPUS_LOCAL_RELEASES_KEEP'] = '1'
            self.assertEqual(before, input_signature(Path('/fake'), {'revision': 70}))
            os.environ['CAMPUS_MUSIC_SCOPE'] = 'all'
            self.assertNotEqual(before, input_signature(Path('/fake'), {'revision': 70}))

    def test_commit_or_manifest_change_changes_signature(self):
        with patch('index.runtime_update.subprocess.check_output',return_value=b'commit-a'):
            first=input_signature(Path('/fake'),{'revision':62})
            self.assertNotEqual(first,input_signature(Path('/fake'),{'revision':63}))
        with patch('index.runtime_update.subprocess.check_output',return_value=b'commit-b'):
            self.assertNotEqual(first,input_signature(Path('/fake'),{'revision':62}))


class MasterSourceTests(RuntimeTestCase):
    def schema(self, root):
        path = root / 'repos/toolkit/src/hatsuboshi_master/proto/schema.pb'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'candidate schema')
        return path

    def test_api_snapshot_changes_signature_without_master_git_checkout(self):
        with patch('index.runtime_update.subprocess.check_output', return_value=b'commit') as git:
            one = input_signature(Path('/fake'), {}, {'version': 'one'})
            two = input_signature(Path('/fake'), {}, {'version': 'two'})
            self.assertNotEqual(one, two)
            self.assertTrue(all('/fake/master' not in call.args[0] for call in git.call_args_list))

    def test_fetch_masterdata_pins_current_snapshot(self):
        from index.runtime_update import fetch_masterdata
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snapshot = root / 'cache/masterdb/versions/one'
            snapshot.mkdir(parents=True)
            (snapshot / 'snapshot.json').write_text('{"version":"one"}')
            (root / 'cache/masterdb/current').symlink_to(snapshot)
            schema = self.schema(root)
            with patch.dict(os.environ, {'CAMPUS_MASTER_SOURCE':'api'}), patch('index.runtime_update.command') as command:
                path, state = fetch_masterdata(root, root/'repos')
            self.assertEqual(path, snapshot.resolve())
            self.assertEqual(state['version'], 'one')
            self.assertIn('hatsuboshi_master', command.call_args.args[0])
            args = command.call_args.args[0]
            self.assertEqual(args[args.index('--schema') + 1], schema)

    def test_failed_master_fetch_cannot_fall_back_to_old_git_tables(self):
        from index.runtime_update import fetch_masterdata
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'CAMPUS_MASTER_SOURCE':'api'}):
            root = Path(folder)
            self.schema(root)
            with patch('index.runtime_update.command', side_effect=RuntimeError('failed')):
                with self.assertRaises(RuntimeError): fetch_masterdata(root, root / 'repos')

    def test_missing_remote_schema_does_not_use_bundled_schema(self):
        from index.runtime_update import fetch_masterdata
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'CAMPUS_MASTER_SOURCE': 'api'}), \
             patch('index.runtime_update.command') as command:
            root = Path(folder)
            with self.assertRaises(FileNotFoundError): fetch_masterdata(root, root / 'repos')
            command.assert_not_called()

    def test_rejected_schema_preserves_previous_release_without_publishing(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'CAMPUS_MASTER_SOURCE': 'api'}, clear=True):
            root = Path(folder)
            schema = self.schema(root)
            previous = root / 'releases/previous'
            previous.mkdir(parents=True)
            (previous / 'manifest.json').write_text('previous release')
            (root / 'current').symlink_to(previous)
            master = root / 'cache/masterdb/versions/previous'
            master.mkdir(parents=True)
            (master / 'snapshot.json').write_text('{"version":"previous"}')
            (master.parent.parent / 'current').symlink_to(master)
            with patch('index.runtime_update.sync_repo'), \
                 patch('index.runtime_update.command', side_effect=subprocess.CalledProcessError(1, 'masterdb')), \
                 patch('index.runtime_update.fetch_manifest') as fetch, \
                 patch('index.runtime_update.publish') as publish:
                self.assertFalse(update(root))
                fetch.assert_not_called()
                publish.assert_not_called()
            self.assertEqual((root / 'current').resolve(), previous.resolve())
            self.assertEqual((master.parent.parent / 'current').resolve(), master.resolve())
            self.assertEqual(schema.read_bytes(), b'candidate schema')


class VoiceRuntimeTests(RuntimeTestCase):
    def test_api_masterdb_and_bank_index_are_used_together(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_MASTER_SOURCE': 'api'}, clear=True):
            root = Path(folder)
            master = root / 'master-snapshot'
            with patch('index.runtime_update.sync_repo') as sync, \
                 patch('index.runtime_update.fetch_masterdata', return_value=(master, {'version': 'one'})), \
                 patch('index.runtime_update.fetch_manifest', return_value={'revision': 67}), \
                 patch('index.runtime_update.input_signature', return_value='new'), \
                 patch('index.runtime_update.command') as command, \
                 patch('index.runtime_update.publish', return_value='new'):
                self.assertTrue(update(root))
                self.assertNotIn('master', [call.args[1] for call in sync.call_args_list])
                calls = [call.args[0] for call in command.call_args_list]
                extract = next(args for args in calls if 'index.audio_extract' in args)
                self.assertNotIn('--format', extract)
                self.assertNotIn('--bitrate', extract)
                catalog = next(args for args in calls if 'index' in args)
                self.assertEqual(catalog[catalog.index('--masterdata') + 1], master)
                export = next(args for args in calls if 'index.web_export' in args)
                self.assertEqual(export[export.index('--official-profiles') + 1], root / 'cache/official-profiles.json')

    def test_only_official_profile_change_updates_input_signature(self):
        with patch('index.runtime_update.subprocess.check_output', return_value=b'commit'):
            first = input_signature(Path('/fake'), {'revision': 89}, {'version': 'same'}, {'new': {'introduction': 'Old'}})
            changed = input_signature(Path('/fake'), {'revision': 89}, {'version': 'same'}, {'new': {'introduction': 'New'}})
            self.assertNotEqual(first, changed)
