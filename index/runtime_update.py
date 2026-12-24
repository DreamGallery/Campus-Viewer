"""Container-only resource initialization and scheduled, atomic publication."""
import argparse
import hashlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import traceback

from .io import atomic_write
from .local_releases import KEEP_ENV, prune_local_releases, retention_count
from .resource_archive import prepare_archive, prune_archives
from .audio_download import fetch_manifest
from .voice_bank import valid_bank_path
from .official_profiles import sync_profiles

SOURCES = {
    'master': ('https://github.com/vertesan/gakumasu-diff.git', 'main'),
    'story': ('https://github.com/DreamGallery/Campus-Story.git', 'main'),
    'adv': ('https://github.com/DreamGallery/Campus-adv-txts.git', 'main'),
    'toolkit': ('https://github.com/DreamGallery/HatsuboshiToolkit.git', 'API'),
}


def command(args, cwd=None):
    subprocess.run([str(a) for a in args], cwd=cwd, check=True, timeout=6 * 3600,
                   env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def sync_repo(root, key, url, branch):
    target = root / key
    # These checkouts belong exclusively to the updater, never to an operator's worktree.
    if not (target / '.git').exists():
        temp = root / (key + '.clone')
        if temp.exists():
            shutil.rmtree(temp)
        command(['git', 'clone', '--branch', branch, '--single-branch', url, temp])
        os.replace(temp, target)
    else:
        dirty = subprocess.check_output(['git', '-C', str(target), 'status', '--porcelain'])
        if dirty.strip():
            raise RuntimeError(f'{key}: checkout has local changes; refusing update')
        # Upstream data/tool branches may be rewritten; only update our clean managed checkout.
        command(['git', '-C', target, 'fetch', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}'])
        command(['git', '-C', target, 'checkout', '--detach', f'refs/remotes/origin/{branch}'])
    return target


def master_source():
    source = os.getenv('CAMPUS_MASTER_SOURCE', 'api')
    if source not in ('api', 'git'):
        raise ValueError('CAMPUS_MASTER_SOURCE must be api or git')
    return source


def fetch_masterdata(root, repos):
    if master_source() == 'git':
        return repos / 'master', None
    output = root / 'cache/masterdb'
    schema = repos / 'toolkit/src/hatsuboshi_master/proto/schema.pb'
    if not schema.is_file():
        raise FileNotFoundError('Toolkit checkout does not contain a masterdb schema')
    # The installed parser stays pinned; only descriptors come from the synced API branch.
    # It validates every table before atomically replacing masterdb/current. Let failures
    # stop this update so an old masterdb cannot be published with a new resource release.
    command([sys.executable, '-m', 'hatsuboshi_master', '--output', output, '--schema', schema])
    # Resolve once: all build stages must consume the same immutable snapshot.
    snapshot = (output / 'current').resolve(strict=True)
    state = json.loads((snapshot / 'snapshot.json').read_text())
    return snapshot, state


def input_signature(repos, manifest, master_snapshot=None, official_profiles=None):
    commits = {key: subprocess.check_output(['git', '-C', str(repos / key), 'rev-parse', 'HEAD']).decode().strip()
               for key in SOURCES if key != 'master' or master_snapshot is None}
    code = hashlib.sha256()
    for path in sorted(Path(__file__).parent.rglob('*.py')):
        code.update(path.relative_to(Path(__file__).parent).as_posix().encode())
        code.update(path.read_bytes())
    # Store only a digest: configuration can include private endpoints or credentials.
    # Local retention does not change published resources or require a rebuild.
    config = {k: v for k, v in os.environ.items() if k.startswith('CAMPUS_') and k != KEEP_ENV}
    return hashlib.sha256(json.dumps({'commits': commits, 'manifest': manifest,
        'code': code.hexdigest(), 'config': config, 'master': master_snapshot,
        'official_profiles': official_profiles}, sort_keys=True).encode()).hexdigest()


def link_copy(src, dst):
    """Published cache files are immutable: producers replace files, never edit in place."""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def publish(root, cache, repos, manifest=None, inputs=None):
    releases = root / 'releases'
    releases.mkdir(exist_ok=True)
    name = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + uuid.uuid4().hex[:8]
    stage = releases / ('.' + name)
    stage.mkdir()
    try:
        shutil.copytree(cache / 'web', stage / 'web', copy_function=link_copy)
        # Use only this snapshot's planned ACBs. Cached stale files stay private.
        (stage / 'audio').mkdir()
        for item in json.loads((cache / 'audio/download-plan.json').read_bytes())['resources']:
            filename = item['name']
            bank = cache / 'audio/banks' / filename
            if (not valid_bank_path('banks/' + filename) or bank.is_symlink()
                    or not bank.is_file() or bank.stat().st_size != item['size']):
                raise ValueError('Invalid voice bank in publication')
            target = stage / 'audio' / filename
            link_copy(bank, target)
            # NamedTemporaryFile defaults to 0600. The local Nginx worker runs without root.
            if os.getenv('CAMPUS_PUBLISH_TARGET', 'local') == 'local':
                target.chmod(0o644)
        if (cache / 'music/library.json').is_file():
            shutil.copytree(cache / 'music', stage / 'music', copy_function=link_copy)
        shutil.copytree(repos / 'story/CSV', stage / 'story/CSV')
        shutil.copytree(repos / 'adv/Resource', stage / 'adv')
        if inputs is not None:
            atomic_write(stage / 'update-inputs.json', {'signature': inputs})
        versions = prepare_archive(root, stage, manifest) if manifest is not None else None
        os.replace(stage, releases / name)
        if os.getenv('CAMPUS_PUBLISH_TARGET', 'local') == 'r2':
            from .r2_publish import publish_release
            publish_release(root, name)
        temp = root / '.current-next'
        temp.unlink(missing_ok=True)
        temp.symlink_to(Path('releases') / name, target_is_directory=True)
        os.replace(temp, root / 'current')
        if versions is not None:
            prune_archives(root, versions)
        return name
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def update(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'update.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Another update is running; skipped', flush=True)
            return False
        cache, repos = root / 'cache', root / 'repos'
        cache.mkdir(exist_ok=True); repos.mkdir(exist_ok=True)
        try:
            previous = json.loads((root / 'status.json').read_text())
        except (FileNotFoundError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        status = {'state': 'updating' if (root / 'current').exists() else 'initializing',
                  'started_at': int(time.time()), 'last_success': previous.get('last_success'),
                  'release': previous.get('release')}
        def phase(label):
            print(f'Updater: {label}', flush=True)
            status['phase'] = label
            atomic_write(root / 'status.json', status)
            (root / 'status.json').chmod(0o644)
        try:
            phase('检查更新器配置')
            try:
                keep_releases = retention_count()
            except ValueError as exc:
                print(f'Updater: {exc}', flush=True)
                raise
            phase('同步文本与 masterdata')
            for key, (url, branch) in SOURCES.items():
                if key == 'master' and master_source() == 'api':
                    continue
                sync_repo(repos, key, os.getenv(f'CAMPUS_{key.upper()}_REPO', url), os.getenv(f'CAMPUS_{key.upper()}_BRANCH', branch))
            phase('从游戏 API 获取并验证 masterdb' if master_source() == 'api' else '读取 Git masterdata')
            masterdata, master_snapshot = fetch_masterdata(root, repos)
            phase('同步官网角色资料')
            official_path = cache / 'official-profiles.json'
            official_profiles = sync_profiles(masterdata, official_path)
            phase('检查游戏资源清单与仓库提交')
            manifest = fetch_manifest(config_repo=repos / 'toolkit', config_ref='HEAD')
            inputs = input_signature(repos, manifest, master_snapshot, official_profiles)
            saved = root / 'current/update-inputs.json'
            if os.getenv('CAMPUS_FORCE_UPDATE') != '1' and saved.exists() and json.loads(saved.read_text()).get('signature') == inputs:
                status.update(state='ready', revision=manifest['revision'], release=(root / 'current').resolve().name)
                phase('仓库、游戏资源与官网资料未变化，跳过构建和上传')
                prune_local_releases(root, keep_releases)
                return True
            atomic_write(cache / 'audio/OctoManifest.json', manifest)
            generated = cache / 'generated'
            def run(module, *args):
                command([sys.executable, '-m', 'index' + ('.' + module if module else ''), *args])
            phase('构建剧情索引')
            run('', '--masterdata', masterdata, '--stories', repos / 'story', '--output', generated / 'story-index.json', '--strict')
            phase('下载语音资源')
            run('audio_download', '--adv', repos / 'adv/Resource', '--catalog', generated / 'story-index.json', '--config-repo', repos / 'toolkit', '--config-ref', 'HEAD', '--manifest', cache / 'audio/OctoManifest.json', '--output', cache / 'audio', '--workers', os.getenv('CAMPUS_DOWNLOAD_WORKERS', '4'))
            phase('校验原始语音包并定位 HCA 片段')
            run('audio_extract', '--directory', cache / 'audio', '--decoder', os.getenv('CAMPUS_DECODER', '/usr/local/bin/vgmstream-cli'),
                '--workers', os.getenv('CAMPUS_EXTRACT_WORKERS', '2'))
            phase('生成语音对应索引')
            run('voice_index', '--catalog', generated / 'story-index.json', '--stories', repos / 'story', '--adv', repos / 'adv/Resource', '--audio-root', cache / 'audio', '--output', generated / 'voice-index')
            phase('下载和解包网页图片')
            run('web_assets', '--catalog', generated / 'story-index.json', '--manifest', cache / 'audio/OctoManifest.json', '--cache', cache / 'images/bundles', '--output', cache / 'web/assets')
            phase('下载歌曲、解码 FLAC 并生成同步歌词')
            music_ids = os.getenv('CAMPUS_MUSIC_IDS', '').split()
            run('music_preview', '--masterdata', masterdata, '--manifest', cache / 'audio/OctoManifest.json',
                '--cache', cache / 'music-source', '--output', cache / 'music',
                '--decoder', os.getenv('CAMPUS_DECODER', '/usr/local/bin/vgmstream-cli'),
                '--scope', os.getenv('CAMPUS_MUSIC_SCOPE', 'vocal'), *(['--ids', *music_ids] if music_ids else []))
            phase('生成并检查网页目录')
            run('web_export', '--catalog', generated / 'story-index.json', '--masterdata', masterdata, '--stories', repos / 'story', '--assets', cache / 'web/assets/manifest.json', '--voices', generated / 'voice-index/manifest.json', '--official-profiles', official_path, '--output', cache / 'web/catalog')
            command([sys.executable, '/app/scripts/verify_web_export.py', '--catalog', generated / 'story-index.json', '--web', cache / 'web'])
            phase('打包并发布资源版本')
            manifest = json.loads((cache / 'audio/OctoManifest.json').read_text())
            revision = manifest['revision']
            status.update(revision=revision, release=publish(root, cache, repos, manifest, inputs), last_success=int(time.time()), state='ready')
            prune_local_releases(root, keep_releases)
            phase('更新完成')
            return True
        except Exception as exc:
            status.update(state='error', error=type(exc).__name__ + '；请查看更新器日志')
            phase(status.get('phase', '初始化'))
            print(f'Update failed during {status["phase"]}: {type(exc).__name__}', flush=True)
            # Report code locations without exception messages, locals, URLs or credentials.
            for frame in traceback.extract_tb(exc.__traceback__):
                print(f'  at {Path(frame.filename).name}:{frame.lineno} in {frame.name}', flush=True)
            return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    root = Path(os.getenv('CAMPUS_RUNTIME_ROOT', '/runtime'))
    interval = max(300, int(os.getenv('CAMPUS_UPDATE_INTERVAL', '21600')))
    while True:
        print(f'Updater: 开始检查仓库与游戏资源更新 ({time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())})', flush=True)
        ok = update(root)
        if args.once:
            return 0 if ok else 1
        delay = interval if ok else min(interval, 900)
        next_check = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(time.time() + delay))
        result = '本轮更新完成' if ok else '本轮未完成，将重试'
        print(f'Updater: {result}；下次检查 {next_check}（等待 {delay} 秒）', flush=True)
        time.sleep(delay)


if __name__ == '__main__':
    raise SystemExit(main())
