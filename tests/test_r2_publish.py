import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from botocore.exceptions import ClientError
from index.r2_publish import publish_release, UploadProgress, list_media, digest

class S3:
    def __init__(self): self.objects={}; self.metadata={}; self.fail=None; self.uploads=[]; self.content_types={}; self.heads=[]; self.list_pages=0
    def get_object(self, Bucket, Key):
        if Key not in self.objects: raise ClientError({'Error':{'Code':'NoSuchKey'}}, 'GetObject')
        return {'Body':io.BytesIO(self.objects[Key]),'ETag':'etag'}
    def get_paginator(self, name):
        assert name == 'list_objects_v2'
        return self
    def paginate(self, Bucket, Prefix, PaginationConfig):
        assert PaginationConfig['PageSize'] == 1000
        items = [{'Key': k, 'Size': len(v)} for k, v in self.objects.items() if k.startswith(Prefix)]
        for start in range(0, max(1, len(items)), 1000):
            self.list_pages += 1
            yield {'Contents': items[start:start + 1000]}
    def head_object(self, Bucket, Key):
        self.heads.append(Key)
        if Key not in self.objects: raise ClientError({'Error':{'Code':'404'}}, 'HeadObject')
        return {'Metadata':self.metadata.get(Key,{})}
    def upload_file(self, filename, bucket, key, ExtraArgs, Callback, **kwargs):
        if self.fail and self.fail in key: raise RuntimeError('network failed')
        self.content_types[key]=ExtraArgs['ContentType'];self.objects[key]=Path(filename).read_bytes();self.metadata[key]=ExtraArgs['Metadata'];self.uploads.append(key);Callback(len(self.objects[key]))
    def put_object(self, Bucket, Key, Body, **kwargs):
        if kwargs.get('IfNoneMatch') == '*' and Key in self.objects: raise RuntimeError('conflict')
        self.objects[Key]=Body
    def delete_object(self, Bucket, Key): self.objects.pop(Key,None)

class R2Tests(unittest.TestCase):
    def stage(self,root,name):
        stage=root/'releases'/name
        files={'web/catalog/manifest.json':json.dumps({'base_path':'/catalog/builds/one','image':'/assets/images/a.png'}),
               'web/catalog/builds/one/chapters/a.json':json.dumps({'url':'/audio/b/1.wav'}),
               'web/assets/images/a.png':'image','audio/b/1.wav':'audio','story/CSV/a.csv':'csv','adv/a.txt':'txt',
               'resource-versions.json':json.dumps({'revision':62,'versions':[]}), 'resource-snapshot.json':'{}'}
        for name,value in files.items():
            path=stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(value)
    def test_voice_formats_are_published_with_browser_audio_types(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); self.stage(root, 'voice'); s3 = S3()
            for ext in ('flac', 'mp3', 'm4a'):
                (root / 'releases/voice/audio/b' / ('clip.' + ext)).write_bytes(ext.encode())
            (root / 'releases/voice/web/catalog/builds/one/chapters/a.json').write_text(json.dumps({
                'clips': [{'url': '/audio/b/clip.' + ext} for ext in ('flac', 'mp3', 'm4a')]}))
            publish_release(root, 'voice', s3)
            for ext, mime in [('flac', 'audio/flac'), ('mp3', 'audio/mpeg'), ('m4a', 'audio/mp4')]:
                key = next(k for k in s3.uploads if k.endswith('/clip.' + ext))
                self.assertEqual(s3.content_types[key], mime)

    def test_bank_ranges_share_one_hashed_object_across_chapters_and_releases(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); s3 = S3()
            raw = b'0123456789'
            key = 'media/' + hashlib.sha256(raw).hexdigest() + '/voice.acb'
            for release, base in [('first', ''), ('next', 'https://media.example.test')]:
                self.stage(root, release)
                stage = root/'releases'/release
                chapters = stage/'web/catalog/builds/one/chapters'
                for name in ('a','b'):
                    (stage/'audio'/(name+'.acb')).write_bytes(raw)
                    clips = [{'url':'/audio/'+name+'.acb', 'offset':n, 'length':3,
                              'bank_size':len(raw), 'label':name} for n in (2, 7)]
                    (chapters/(name+'.json')).write_text(json.dumps({'clips':clips}))
                (stage/'audio/unused.acb').write_bytes(b'ignore')
                os.environ['CAMPUS_R2_PUBLIC_BASE_URL'] = base
                publish_release(root, release, s3)
                if not base: (root/'current').symlink_to(stage)
                mapping = json.loads(s3.objects[f'test/releases/{release}/file-map.json'])['files']
                for name in ('a','b'):
                    published = json.loads(s3.objects['test/'+mapping[f'web/catalog/builds/one/chapters/{name}.json']])
                    expected_url = (base + '/test' if base else '') + '/' + key
                    self.assertEqual(published['clips'], [
                        {'url':expected_url,'offset':n,'length':3,'bank_size':len(raw),'label':name}
                        for n in (2, 7)])
            self.assertEqual([k for k in s3.uploads if k.endswith('.acb')], ['test/'+key])
            self.assertEqual([k for k in s3.heads if k.endswith('.acb')], ['test/'+key])
            self.assertEqual(s3.objects['test/'+key], raw)
            self.assertEqual(s3.content_types['test/'+key], 'application/octet-stream')

    def test_invalid_voice_bank_ranges_block_publication_before_upload(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); self.stage(root, 'first'); s3 = S3()
            stage = root/'releases/first'
            (stage/'audio/a.acb').write_bytes(b'0123456789')
            chapter = stage/'web/catalog/builds/one/chapters/a.json'
            for offset, length, size in [(-1,1,10), (0,1,10), (1,0,10), (9,2,10), (1,1,9), (True,1,10)]:
                with self.subTest(offset=offset, length=length, size=size):
                    chapter.write_text(json.dumps({'url':'/audio/a.acb', 'offset':offset,
                                                   'length':length, 'bank_size':size}))
                    with self.assertRaises(ValueError):
                        publish_release(root, 'first', s3)
                    self.assertEqual(s3.uploads, [])
                    self.assertNotIn('test/current.json', s3.objects)

    def test_large_voice_bank_is_published_for_bounded_range_reads(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); self.stage(root, 'large'); s3 = S3()
            stage = root/'releases/large'
            (stage/'audio/a.acb').write_bytes(b'0123456789')
            (stage/'web/catalog/builds/one/chapters/a.json').write_text(json.dumps({
                'url':'/audio/a.acb', 'offset':4, 'length':5, 'bank_size':10}))
            with patch('index.r2_publish.MAX_CACHED_BANK', 9):
                publish_release(root, 'large', s3)
            self.assertEqual(sum(k.endswith('/voice-large.acb') for k in s3.uploads), 1)

    def test_unused_cached_media_is_not_hashed_or_uploaded(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); self.stage(root, 'first'); s3 = S3()
            stage = root / 'releases/first'
            unused = [stage/'audio/b/unused.flac', stage/'web/assets/images/unused.webp']
            for path in unused: path.write_bytes(b'unused')
            # Two local references to identical named audio need only one upload.
            (stage/'audio/c').mkdir()
            (stage/'audio/c/1.wav').write_bytes(b'audio')
            chapter = stage/'web/catalog/builds/one/chapters/a.json'
            chapter.write_text(json.dumps({'clips': ['/audio/b/1.wav', '/audio/c/1.wav']}))
            with patch('index.r2_publish.digest', wraps=digest) as hashed:
                publish_release(root, 'first', s3)
            checked = [call.args[0] for call in hashed.call_args_list]
            self.assertTrue(all(path not in checked for path in unused))
            self.assertFalse(any('/unused.' in key for key in s3.uploads))
            self.assertEqual(sum('/media/' in key for key in s3.uploads), 2)
            mapping = json.loads(s3.objects['test/releases/first/file-map.json'])['files']
            clips = json.loads(s3.objects['test/'+mapping['web/catalog/builds/one/chapters/a.json']])['clips']
            self.assertEqual(clips[0], clips[1])

    def test_official_profiles_remain_in_published_catalog(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT': 'https://test', 'CAMPUS_R2_BUCKET': 'b', 'CAMPUS_R2_PREFIX': 'test',
                'AWS_ACCESS_KEY_ID': 'test', 'AWS_SECRET_ACCESS_KEY': 'test'}):
            root = Path(folder); self.stage(root, 'profiles'); s3 = S3()
            manifest = root / 'releases/profiles/web/catalog/manifest.json'
            data = json.loads(manifest.read_text())
            profile = {'introduction': 'Official text', 'quote': ['Quote'],
                       'photo': 'https://gakuen.idolmaster-official.jp/assets/img/idol/sample/thumb.png',
                       'voices': ['https://gakuen.idolmaster-official.jp/assets/sample/voice/voice_1.mp3']}
            data['characters'] = [{'id': 'new', 'official_profile': profile}]
            manifest.write_text(json.dumps(data))
            publish_release(root, 'profiles', s3)
            mapping = json.loads(s3.objects['test/releases/profiles/file-map.json'])['files']
            published = json.loads(s3.objects['test/' + mapping['web/catalog/manifest.json']])
            self.assertEqual(published['characters'][0]['official_profile'], profile)

    def test_missing_or_escaping_media_prevents_publication(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
                'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(folder); self.stage(root, 'first'); s3 = S3()
            chapter = root/'releases/first/web/catalog/builds/one/chapters/a.json'
            for url in ('/audio/b/missing.flac', '/audio/../resource-snapshot.json'):
                with self.subTest(url=url):
                    chapter.write_text(json.dumps({'url': url}))
                    with self.assertRaises((FileNotFoundError, ValueError)):
                        publish_release(root, 'first', s3)
                    self.assertEqual(s3.uploads, [])
                    self.assertNotIn('test/current.json', s3.objects)

    def test_atomic_failure_dedupe_and_original_release_unchanged(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'CAMPUS_R2_ENDPOINT':'https://test','CAMPUS_R2_BUCKET':'b','CAMPUS_R2_PREFIX':'test','AWS_ACCESS_KEY_ID':'test','AWS_SECRET_ACCESS_KEY':'test','CAMPUS_R2_PUBLIC_BASE_URL':'https://assets.test'}):
            root=Path(d);s3=S3();self.stage(root,'first')
            publish_release(root,'first',s3)
            mapping=json.loads(s3.objects['test/releases/first/file-map.json'])['files']
            data=json.loads(s3.objects['test/'+mapping['web/catalog/manifest.json']])
            self.assertEqual(data['base_path'],'/catalog/releases/first/builds/one')
            self.assertTrue(data['image'].startswith('https://assets.test/test/media/'))
            self.assertIn('/assets/images/',(root/'releases/first/web/catalog/manifest.json').read_text())
            (root/'current').symlink_to(root/'releases/first',target_is_directory=True)
            self.stage(root,'second');(root/'releases/second/adv/a.txt').write_text('changed');s3.fail='/a.txt';before=s3.objects['test/current.json']
            with self.assertRaises(RuntimeError):publish_release(root,'second',s3)
            self.assertEqual(before,s3.objects['test/current.json'])
            s3.fail=None;publish_release(root,'second',s3)
            self.assertEqual(json.loads(s3.objects['test/current.json'])['release'],'second')
            self.assertEqual(len([k for k in s3.uploads if '/media/' in k]),2)
            self.assertEqual(len([k for k in s3.heads if '/media/' in k]),2)
            self.assertEqual(len([k for k in s3.uploads if k.endswith('/a.csv')]),1)
            second_map=json.loads(s3.objects['test/releases/second/file-map.json'])['files']
            self.assertEqual(mapping['story/CSV/a.csv'],second_map['story/CSV/a.csv'])
            self.assertNotEqual(mapping['adv/a.txt'],second_map['adv/a.txt'])
    def test_legacy_csv_reused_without_reupload(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test', 'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root=Path(d);s3=S3();self.stage(root,'old');self.stage(root,'new')
            (root/'current').symlink_to(root/'releases/old')
            s3.objects['test/current.json']=b'{"release":"old"}'
            s3.objects['test/releases/old/story/CSV/a.csv']=b'csv'
            s3.objects['test/releases/old/adv/a.txt']=b'txt'
            publish_release(root,'new',s3)
            mapping=json.loads(s3.objects['test/releases/new/file-map.json'])['files']
            self.assertEqual(mapping['story/CSV/a.csv'],'releases/old/story/CSV/a.csv')
            self.assertFalse(any(k.endswith('/a.csv') or k.endswith('/a.txt') for k in s3.uploads))

    def test_missing_text_is_restored_after_remote_cleanup(self):
        env = {'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
               'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}
        for kind in ('hashed', 'legacy', 'no_map'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                root = Path(folder)
                s3 = S3()
                self.stage(root, 'old')
                self.stage(root, 'new')
                (root / 'current').symlink_to(root / 'releases/old')
                if kind == 'hashed':
                    publish_release(root, 'old', s3)
                    mapping = json.loads(s3.objects['test/releases/old/file-map.json'])['files']
                    del s3.objects['test/' + mapping['adv/a.txt']]
                else:
                    s3.objects['test/current.json'] = b'{"release":"old"}'
                    if kind == 'legacy':
                        s3.objects['test/releases/old/file-map.json'] = json.dumps({'files': {
                            'adv/a.txt': 'releases/original/adv/a.txt',
                            'story/CSV/a.csv': 'releases/original/story/CSV/a.csv'}}).encode()
                        s3.objects['test/releases/original/story/CSV/a.csv'] = b'csv'
                publish_release(root, 'new', s3)
                mapping = json.loads(s3.objects['test/releases/new/file-map.json'])['files']
                self.assertTrue(mapping['adv/a.txt'].startswith('text/'))
                self.assertEqual(s3.objects['test/' + mapping['adv/a.txt']], b'txt')
                self.assertTrue(all('test/' + key in s3.objects for key in mapping.values()))
                if kind == 'legacy':
                    self.assertEqual(mapping['story/CSV/a.csv'], 'releases/original/story/CSV/a.csv')

    def test_hashed_text_is_read_once_without_reading_previous_release(self):
        env = {'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test',
               'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            root = Path(folder); s3 = S3(); self.stage(root, 'first'); self.stage(root, 'second')
            publish_release(root, 'first', s3)
            (root / 'current').symlink_to(root / 'releases/first')
            # A changed file of the same size must still get a different immutable key.
            (root / 'releases/second/adv/a.txt').write_text('new')
            with patch('index.r2_publish.digest', wraps=digest) as hashed:
                publish_release(root, 'second', s3)
            checked = [call.args[0] for call in hashed.call_args_list]
            for relative in ['story/CSV/a.csv', 'adv/a.txt']:
                self.assertEqual(checked.count(root / 'releases/second' / relative), 1)
                self.assertNotIn(root / 'releases/first' / relative, checked)
            self.assertEqual(len([key for key in s3.uploads if key.endswith('/a.csv')]), 1)
            self.assertEqual(len([key for key in s3.uploads if key.endswith('/a.txt')]), 2)

    def test_media_inventory_pagination_and_prefix_isolation(self):
        s3 = S3()
        s3.objects = {f'test/media/{i}/a.wav': b'abc' for i in range(2001)}
        s3.objects['foreign/media/a'] = b'foreign'
        s3.objects['test/releases/a'] = b'index'
        result = list_media(s3, 'b', 'test')
        self.assertEqual(len(result), 2001)
        self.assertEqual(s3.list_pages, 3)
        self.assertEqual(result['media/2000/a.wav'], 3)

    def test_size_mismatch_does_not_publish_or_overwrite(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'CAMPUS_R2_ENDPOINT':'https://test', 'CAMPUS_R2_BUCKET':'b', 'CAMPUS_R2_PREFIX':'test', 'AWS_ACCESS_KEY_ID':'test', 'AWS_SECRET_ACCESS_KEY':'test'}):
            root = Path(d); self.stage(root, 'first'); s3 = S3()
            key = 'test/media/' + hashlib.sha256(b'audio').hexdigest() + '/1.wav'
            s3.objects[key] = b'wrong-size'
            with self.assertRaisesRegex(RuntimeError, 'size mismatch'):
                publish_release(root, 'first', s3)
            self.assertNotIn('test/current.json', s3.objects)
            self.assertEqual(s3.objects[key], b'wrong-size')

    def test_missing_baseline_refuses_to_replace_existing_remote(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'CAMPUS_R2_ENDPOINT':'https://test','CAMPUS_R2_BUCKET':'b','CAMPUS_R2_PREFIX':'test','AWS_ACCESS_KEY_ID':'test','AWS_SECRET_ACCESS_KEY':'test'}):
            root=Path(d);self.stage(root,'new');s3=S3();s3.objects['test/current.json']=b'{"release":"old"}'
            with self.assertRaisesRegex(RuntimeError,'baseline'):publish_release(root,'new',s3)
            self.assertEqual(s3.uploads,[])

class ProgressTests(unittest.TestCase):
    def test_counts_bytes_skip_failure_and_final_output(self):
        with patch('sys.stdout', new_callable=io.StringIO) as output:
            with UploadProgress('测试', 3) as progress:
                progress.transferred(1048576)
                progress.finish('uploaded')
                progress.finish('skipped')
                progress.finish('failed')
        self.assertIn('3/3 (100.0%)', output.getvalue())
        self.assertIn('已上传=1 已跳过=1 失败=1', output.getvalue())
        self.assertIn('本轮传输=1.0 MiB', output.getvalue())
        self.assertFalse(progress.thread.is_alive())
