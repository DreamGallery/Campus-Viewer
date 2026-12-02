import SectionTitle from "../SectionTitle";
import Select from '../Select';
import { taskDatePages } from './date-pages';
import { TaskExport } from './TaskExport';
import { exportTxt, downloadFile } from './export';
import { memo, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Link } from 'react-router-dom';
import { api, Auth, Github, decode, encode, Issue } from './github';
import { CsvDataLine, CsvTextInfo, extractInfoFromCsvText, mergeTranslation, toCsvText } from './upstream/csv';
import { displayWorkUser, findWorkUser, subscribeWorkUsers, workUsersVersion, applyTrack, completeStage, completionPath, docFromIssue, DocTask, draftInfoOf, fetchRecordForWrite, myStatusOf, sameWorkUser, saveDraft, setAssigneeUsers, syncRecordTracks, TrackKey, validateRowsHtmlTags, WORK_BRANCH, WORK_OWNER, WORK_REPO } from './upstream/workflow';
import { docStatus, STORY_LABELS, storyKind } from './upstream/document-filter';
import { ArrowLeft, LayoutGrid, List, UserRound } from 'lucide-react';
import { useCatalog, type ChapterVoices } from '../catalog';
import { usePageLoading } from '../page-loading';
import { VoicePlayer } from './VoicePlayer';
import { CompletionStats } from './CompletionStats';
import { TranslationInput } from './TranslationInput';
import { ConfirmDialog } from './ConfirmDialog';
import { hasTranslation, longLines, textBody } from './text-format';
import { chapterVoiceMap, type VoiceLine } from './voice-map';
import './workbench.css';

const message = (e: unknown) => e instanceof Error ? e.message : String(e);
function download(text: string, name: string) {
  const url = URL.createObjectURL(new Blob(['\uFEFF', text], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function saveBrowserDraft(storageKey: string, sourceHash: string, doc: CsvTextInfo) {
  localStorage.setItem(storageKey, JSON.stringify({ sha256: sourceHash, csv: toCsvText(doc, { preserveTrailingNewlines: true }), savedAt: new Date().toISOString() }));
}
type RemoteStage = 'ai' | 'translated' | 'proofread' | 'draft';
const REMOTE_LOAD_LABELS: Record<RemoteStage, string> = {
  ai: '载入机器译文',
  translated: '载入翻译稿',
  proofread: '载入校对稿',
  draft: '恢复远端草稿',
};

export function Login({ auth, refresh, beforeLogin }: { auth: Auth | null; refresh: () => void; beforeLogin?: () => boolean }) {
  const [error, setError] = useState('');
  useSyncExternalStore(subscribeWorkUsers, workUsersVersion);
  return <div className="work-login">{auth?.user ? <><span>{findWorkUser(auth.user.login)?.[0] || auth.user.name || auth.user.login}</span><button onClick={() => { api('auth/logout', {}, auth.csrf).then(refresh).catch(e => setError(message(e))); }}>退出登录</button></> : auth?.configured ? <a className="work-button" href={'/api/auth/login?returnTo=' + encodeURIComponent(location.pathname + location.search)} onClick={event => {
    if (beforeLogin && !beforeLogin()) event.preventDefault();
  }}>GitHub 登录</a> : <span>{auth ? "GitHub 登录尚未配置" : "正在检查登录状态…"}</span>}{error && <span role="alert">{error}</span>}</div>;
}
export function WorkbenchPage() {
  const usersVersion = useSyncExternalStore(subscribeWorkUsers, workUsersVersion);
  const [auth, setAuth] = useState<Auth | null>(null);
  const [docs, setDocs] = useState<DocTask[]>([]), [error, setError] = useState('');
  const [loading, setLoading] = useState(true), [reload, setReload] = useState(0);
  usePageLoading(loading);
  const [search, setSearch] = useState(''), [mine, setMine] = useState(false);
  const [category, setCategory] = useState('all'), [status, setStatus] = useState('all'), [sort, setSort] = useState('default');
  const [page, setPage] = useState(1);
  const [view, setView] = useState<'cards' | 'list'>(() => {
    try { return localStorage.getItem('campus-workbench-view-v1') === 'list' ? 'list' : 'cards'; }
    catch { return 'cards'; }
  });
  const changeView = (next: 'cards' | 'list') => {
    setView(next);
    try { localStorage.setItem('campus-workbench-view-v1', next); }
    catch { /* The view still switches when browser storage is unavailable. */ }
  };
  const [selectionMode, setSelectionMode] = useState<'export' | TrackKey | null>(null);
  const exportMode = selectionMode === 'export';
  const [claiming, setClaiming] = useState(false), [claimNotice, setClaimNotice] = useState('');
  const eligible = (d: DocTask) => selectionMode === 'export' || !!selectionMode && d[selectionMode].state === '待认领';
  const changeMode = (mode: 'export' | TrackKey) => { setSelectionMode(current => current === mode ? null : mode); setSelected(new Set()); setClaimNotice(''); };
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const refresh = () => { setAuth(null); setDocs([]); setSelected(new Set()); setSelectionMode(null); setReload(n => n + 1); };
  useEffect(() => {
    let active = true;
    setLoading(true); setError(''); setDocs([]);
    async function load() {
      const a = await api<Auth>('auth/status');
      if (!active) return;
      setAuth(a);
      if (!a.canCollaborate) { setAssigneeUsers({}); return; }
      const w = new Github(a);
      const users = await w.getContent(WORK_OWNER, WORK_REPO, WORK_BRANCH, 'users.json').catch(e => { if (e.response?.status !== 404) throw e; return null; });
      if (!active) return;
      setAssigneeUsers(users ? JSON.parse(decode(users.content)) : {});
      const all: DocTask[] = [];
      for (let p = 1; p <= 100; p++) {
        const batch = await api<Issue[]>('github/read', { kind: 'issues', page: p }, a.csrf);
        if (!active) return;
        all.push(...batch.filter(i => !i.pull_request).map(docFromIssue));
        if (batch.length < 100) { setDocs([...new Map(all.map(d => [d.number, d])).values()]); return; }
      }
      throw new Error('任务数量超过加载上限，请在 GitHub 查看');
    }
    load().catch(e => { if (active) setError(message(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [reload]);
  async function claimSelected() {
    if (!auth?.user || !selectionMode || selectionMode === 'export' || claiming) return;
    const role = selectionMode, login = auth.user.login, w = new Github(auth);
    setClaiming(true); setClaimNotice('正在认领…');
    const failures: string[] = []; let completed = 0, processed = 0;
    try {
      for (const number of selected) {
        try {
          const fresh = docFromIssue(await w.getIssue(WORK_OWNER, WORK_REPO, number));
          setDocs(ds => ds.map(d => d.number === number ? fresh : d));
          if (fresh[role].state !== '待认领') throw new Error('该工序已不再待认领');
          await applyTrack(w, number, role, { user: login, state: '进行中' }, true);
          const claimed = { ...fresh, [role]: { user: login, state: '进行中' as const } };
          setDocs(ds => ds.map(d => d.number === number ? claimed : d));
          setSelected(previous => { const next = new Set(previous); next.delete(number); return next; });
          completed++;
          try { await syncRecordTracks(w, fresh.title, claimed.tr, claimed.pr); }
          catch (e) { throw new Error('已认领，但记录同步失败：' + message(e)); }
        } catch (e) { failures.push(`#${number}：${message(e)}`); }
        processed++;
        setClaimNotice(`已认领 ${completed} 项，已处理 ${processed} / ${selected.size} 项`);
      }
    } finally {
      setClaiming(false);
      setClaimNotice(`已认领 ${completed} 项${failures.length ? '\n' + failures.join('\n') : ''}`);
    }
  }
  const shown = useMemo(() => {
    const query = search.trim().toLowerCase();
    const result = docs.filter(d => d.title.toLowerCase().includes(query)
      && (!mine || !!auth?.user && [d.tr.user, d.pr.user].some(u => sameWorkUser(u, auth.user!.login)))
      && (category === 'all' || storyKind(d.title) === category)
      && (status === 'all' || docStatus(d) === status));
    if (sort === 'updated') result.sort((a,b) => Date.parse(b.updatedAt) - Date.parse(a.updatedAt) || a.number - b.number);
    if (sort === 'name') result.sort((a,b) => a.title.localeCompare(b.title, 'ja', { numeric: true }) || a.number - b.number);
    return result;
    // User aliases affect the “my tasks” filter even when the task list is unchanged.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docs, search, mine, auth?.user, category, status, sort, usersVersion]);
  const datePages = useMemo(() => taskDatePages(shown), [shown]);
  const pages = Math.max(1, datePages.length);
  const currentPage = Math.min(page, pages);
  const currentDate = datePages[currentPage - 1];
  const pageTasks = currentDate?.tasks || [];
  const dateNavigation = () => !!datePages.length && <nav className="work-toolbar work-date-pagination" aria-label="协作任务日期分页">
    <button disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>较新日期</button>
    <label>创建日期 <Select aria-label="任务创建日期" value={currentDate.date} onChange={event => setPage(datePages.findIndex(group => group.date === event.target.value) + 1)}>
      {datePages.map(group => <option key={group.date} value={group.date}>{group.date}（{group.tasks.length} 项）</option>)}
    </Select></label>
    <span>{currentPage} / {pages} · 当日 {pageTasks.length} 项 · 北京时间</span>
    <button disabled={currentPage === pages} onClick={() => setPage(currentPage + 1)}>较早日期</button>
  </nav>;
  const workRepositoryUrl = `https://github.com/${encodeURIComponent(auth?.work?.owner || WORK_OWNER)}/${encodeURIComponent(auth?.work?.repo || WORK_REPO)}`;
  return <main className="work-page">
    <SectionTitle en="TRANSLATION" title="翻译协作" />
    <section className="category-directory">
    {error && <p className="work-error" role="alert">{error}<button onClick={refresh}>重试</button></p>}
    {loading && <p role="status">正在读取协作信息…</p>}
    {auth && <div className={auth.canCollaborate ? "work-account" : "work-account work-access"}>
      {!auth.canCollaborate && <p>{auth.user ? '当前账号没有' : '登录并拥有'}<a href={workRepositoryUrl} target="_blank" rel="noopener noreferrer">工作仓库</a>{auth.user ? '的写权限，协作任务已隐藏。' : '写权限后，可查看协作任务。'}</p>}
      <Login auth={auth} refresh={refresh} />
    </div>}
    {auth?.canCollaborate && !loading && !error && <>
      <CompletionStats tasks={docs} login={auth.user?.login || ''} />
      {mine && <button className="back-link" onClick={() => { setMine(false); setPage(1); }}><ArrowLeft size={16} />返回全部任务</button>}
      <div className="work-toolbar">
        <input aria-label="搜索协作任务" placeholder="搜索剧情资源名" value={search} onChange={e => { setSearch(e.target.value); setPage(1); }} />
        {!mine && <button onClick={() => { setMine(true); setPage(1); }}>我的任务</button>}
        <label>剧情分类 <Select aria-label="剧情分类筛选" value={category} onChange={e => { setCategory(e.target.value); setPage(1); }}><option value="all">全部分类</option>{Object.entries(STORY_LABELS).map(([id,name]) => <option key={id} value={id}>{name}</option>)}</Select></label>
        <label>任务状态 <Select aria-label="任务状态" value={status} onChange={e => { setStatus(e.target.value); setPage(1); }}><option value="all">全部状态</option>{['待翻译','翻译中','待校对','校对中','已完成'].map(s => <option key={s}>{s}</option>)}</Select></label>
        <label>排序 <Select aria-label="任务排序" value={sort} onChange={e => { setSort(e.target.value); setPage(1); }}><option value="default">默认顺序</option><option value="updated">最近更新</option><option value="name">剧情名称</option></Select></label>
        {(['export', 'tr', 'pr'] as const).map(mode => <button key={mode} disabled={claiming} aria-pressed={selectionMode === mode} onClick={() => changeMode(mode)}>{selectionMode === mode ? '退出选择' : { export: '选择导出', tr: '认领翻译', pr: '认领校对' }[mode]}</button>)}
      </div>
      <div className="work-results-toolbar">
        <span>{mine ? '我的任务' : '全部任务'} · {shown.length} 项</span>
        <div className="work-view-toggle" role="group" aria-label="任务显示方式">
          <button type="button" aria-pressed={view === 'cards'} onClick={() => changeView('cards')}><LayoutGrid size={16} aria-hidden="true" />卡片</button>
          <button type="button" aria-pressed={view === 'list'} onClick={() => changeView('list')}><List size={16} aria-hidden="true" />列表</button>
        </div>
      </div>
      {!shown.length && <p>没有符合条件的任务</p>}
      {selectionMode && <><div className="work-toolbar"><button disabled={claiming} onClick={() => setSelected(new Set(shown.filter(eligible).map(d => d.number)))}>选择筛选结果</button><button disabled={claiming} onClick={() => setSelected(prev => new Set([...prev, ...pageTasks.filter(eligible).map(d => d.number)]))}>选择本页</button><button disabled={claiming || !selected.size} onClick={() => setSelected(new Set())}>清空选择</button></div>
      {exportMode ? <TaskExport tasks={docs.filter(d => selected.has(d.number))} auth={auth} /> : <div className="work-toolbar"><span>已选 {selected.size} 项 · 仅可选择待认领任务</span><button className="work-primary" disabled={claiming || !selected.size} onClick={claimSelected}>确认认领{selectionMode === 'tr' ? '翻译' : '校对'}</button></div>}</>}
      {claimNotice && <p className="work-export-notice" role="status">{claimNotice}</p>}
      <div className={`work-tasks${view === 'list' ? ' work-tasks-list' : ''}`}>{pageTasks.map(d => {
        const content = <><span className="work-task-summary"><small>{STORY_LABELS[storyKind(d.title)]} · {docStatus(d)}</small><strong title={d.title}>{d.title}</strong></span>{(['tr', 'pr'] as const).map(track => {
          const label = track === 'tr' ? '翻译：' : '校对：';
          const text = `${d[track].state} ${displayWorkUser(d[track].user)}`.trim();
          return <span key={track} className="work-task-track" title={label + text}>{label + text}</span>;
        })}<small className="work-task-updated">更新于 {new Date(d.updatedAt).toLocaleDateString('zh-CN')}</small></>;
        return selectionMode
          ? <button key={d.number} type="button" disabled={claiming || !eligible(d)} className="work-task-option" aria-label={'选择 ' + d.title} aria-pressed={selected.has(d.number)} onClick={() => setSelected(prev => { const next = new Set(prev); if (next.has(d.number)) next.delete(d.number); else next.add(d.number); return next; })}>{content}</button>
          : <Link key={d.number} to={'/chapter/' + encodeURIComponent(d.title) + '?issue=' + d.number}>{content}</Link>;
      })}</div>
      {dateNavigation()}
    </>}
    </section>
  </main>;
}
function Speaker({ name, index, choice }: { name: string; index: number; choice: boolean }) {
  const catalog = useCatalog();
  const normalize = (value: string) => value.replace(/\s+/g, '');
  const matches = (catalog.speaker_avatars || catalog.characters.map(c => ({ ...c, aliases: [c.name, c.first_name] })))
    .filter(c => c.aliases.some(alias => normalize(alias) === normalize(name)));
  const avatar = matches.length === 1 ? matches[0].avatar : null;
  const label = name === '{user}' ? '制作人' : name === '__title__' ? '标题' : name || (choice ? '选项' : '旁白');
  const [failed, setFailed] = useState(false);
  return <div className="work-speaker"><span className="work-speaker-avatar">{avatar && !failed ? <img src={avatar} alt="" loading="lazy" onError={() => setFailed(true)} /> : <UserRound size={24} aria-hidden="true" />}</span><small>{String(index + 1).padStart(3, '0')} · {label}</small></div>;
}
const EditorRow = memo(function EditorRow({ row, index, clips, busy, onChange, onPlay }: {
  row: CsvDataLine; index: number; clips?: VoiceLine['clips']; busy: boolean;
  onChange: (index: number, value: string) => void; onPlay: (audio: HTMLAudioElement) => void;
}) {
  const speaker = <Speaker name={row.name} index={index} choice={row.id === 'select'} />;
  return <article className="work-row"><div className="work-original">{clips?.length ? <VoicePlayer clips={clips} row={index + 1} speaker={speaker} onPlay={onPlay} /> : speaker}<p>{textBody(row.text)}</p></div><TranslationInput index={index} source={row.text} value={row.trans} disabled={busy} onChange={trans => onChange(index, trans)} /></article>;
});
export function ChapterWorkbench({ scriptId, voices }: { scriptId: string; voices?: ChapterVoices }) {
  useSyncExternalStore(subscribeWorkUsers, workUsersVersion);
  const playingAudio = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => { playingAudio.current?.pause(); }, []);
  const [doc, setDoc] = useState<CsvTextInfo | null>(null), [sourceHash, setSourceHash] = useState(''), [auth, setAuth] = useState<Auth | null>(null), [task, setTask] = useState<DocTask | null>(null);
  const [notice, setNotice] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [role, setRole] = useState<TrackKey>('tr'), [search, setSearch] = useState(''), [onlyEmpty, setOnlyEmpty] = useState(false), [changed, setChanged] = useState(false);
  usePageLoading((!doc || !auth) && !error);
  const [searchResults, setSearchResults] = useState<{ query: string; indices: Set<number> | null }>({ query: '', indices: null });
  const composingSearch = useRef(false);
  const importFile = useRef<HTMLInputElement>(null);
  const [revising, setRevising] = useState(false), [remoteReady, setRemoteReady] = useState(false), [remoteLabel, setRemoteLabel] = useState('本地原文'), [draftAvailable, setDraftAvailable] = useState<string | null>(null);
  const [loadConfirmation, setLoadConfirmation] = useState<RemoteStage | null>(null);
  const wrapper = useRef<Github | null>(null), baseRevision = useRef<Record<TrackKey, number>>({ tr: 0, pr: 0 }), storageKey = `campus-draft-v1:${scriptId}`;
  const source = useRef<CsvTextInfo | null>(null);
  const refreshAuth = () => { api<Auth>('auth/status').then(setAuth).catch(e => setError(message(e))); };
  useEffect(() => {
    let active = true;
    api<Auth>('auth/status').then(a => { if (active) setAuth(a); }).catch(e => { if (active) setError(message(e)); });
    api<{ csv: string; sha256: string }>('source/' + encodeURIComponent(scriptId)).then(s => {
      if (!active) return; const parsed = extractInfoFromCsvText(s.csv); source.current = parsed; setSourceHash(s.sha256); setDoc(parsed);
      try { const saved = localStorage.getItem(storageKey); if (saved) { const draft = JSON.parse(saved); if (draft.sha256 === s.sha256) { setDoc(mergeTranslation(parsed, draft.csv)); setNotice('已恢复此浏览器保存的译文；恢复操作不会修改 GitHub 文件'); setRemoteLabel('浏览器草稿'); setChanged(true); } else { setDraftAvailable(draft.csv); setNotice('原文已更新，旧草稿可下载后核对'); } } } catch { setNotice('本地草稿无法恢复，可继续编辑并导出 CSV'); }
    }).catch(e => { if (active) setError(message(e)); });
    return () => { active = false; };
  }, [scriptId, storageKey]);
  useEffect(() => { setRemoteReady(false); wrapper.current = null; }, [auth?.user?.login]);
  useEffect(() => {
    if (!auth?.canCollaborate) { setAssigneeUsers({}); return; }
    let active = true;
    new Github(auth).getContent(WORK_OWNER, WORK_REPO, WORK_BRANCH, 'users.json').then(file => {
      if (active) setAssigneeUsers(JSON.parse(decode(file.content)));
    }).catch(() => { /* Keep original account labels if the directory is unavailable. */ });
    return () => { active = false; };
  }, [auth]);
  useEffect(() => {
    if (!doc || !changed) return;
    try { saveBrowserDraft(storageKey, sourceHash, doc); } catch { setError('浏览器草稿保存失败，请导出 CSV 备份'); }
  }, [doc, changed, sourceHash, storageKey]);
  function saveBeforeLogin() {
    try {
      if (doc && changed) saveBrowserDraft(storageKey, sourceHash, doc);
      return true;
    } catch {
      setError('本地草稿保存失败，尚未跳转。请导出 CSV 备份后再登录。');
      return false;
    }
  }
  function confirmLoad() {
    if (!loadConfirmation) return;
    const stage = loadConfirmation;
    setLoadConfirmation(null);
    void run(() => loadStage(stage));
  }
  async function run(action: () => Promise<void>) { setBusy(true); setError(''); try { await action(); } catch (e) { setError(message(e)); } finally { setBusy(false); } }
  async function connect() {
    if (!auth?.canCollaborate) throw new Error('登录并拥有工作仓库写权限后才能连接任务');
    if (auth.work.owner !== WORK_OWNER || auth.work.repo !== WORK_REPO || auth.work.branch !== WORK_BRANCH) throw new Error('前后端工作仓库配置不一致');
    const w = new Github(auth);
    try { const users = await w.getContent(WORK_OWNER, WORK_REPO, WORK_BRANCH, 'users.json'); setAssigneeUsers(JSON.parse(decode(users.content))); } catch (e) { if ((e as { response?: { status: number } }).response?.status !== 404) throw e; }
    const matches = await api<Issue[]>('github/read', { kind: 'findIssue', scriptId }, auth.csrf); const found = matches[0] && docFromIssue(matches[0]);
    if (!found) throw new Error('工作仓库尚未建立本章节任务；可以先本地编辑并导出 CSV');
    const record = await fetchRecordForWrite(w, scriptId);
    baseRevision.current = { tr: Number(record.translation?.revision || 0), pr: Number(record.proofread?.revision || 0) };
    // Read all editable stage files now, before editing, to retain a conflict baseline.
    for (const r of ['tr', 'pr'] as const) {
      const paths = [completionPath(found.aiPath, scriptId, r), draftInfoOf(record, r, auth.user?.login || '')?.path];
      for (const path of paths) if (path) try { await w.getContent(WORK_OWNER, WORK_REPO, WORK_BRANCH, path); } catch (e) { if ((e as { response?: { status: number } }).response?.status !== 404) throw e; }
    }
    wrapper.current = w; setTask(found); setRemoteReady(true); setNotice('已连接任务。连接操作不会载入远端译文；如需载入，请点击对应按钮。');
  }
  async function loadStage(stage: RemoteStage) {
    if (!task || !wrapper.current || !source.current) return;
    const w = wrapper.current;
    const record = await fetchRecordForWrite(w, scriptId);
    const draft = draftInfoOf(record, role, auth?.user?.login || '');
    if (stage === 'draft' && (!draft || draft.stale)) throw new Error(draft?.stale ? '远端草稿基于旧版本，请在 GitHub 下载后核对' : '没有远端草稿');
    const path = stage === 'ai' ? task.aiPath : stage === 'translated' ? task.translatedPath : stage === 'proofread' ? task.proofreadPath : draft!.path;
    const file = await w.getContent(WORK_OWNER, WORK_REPO, WORK_BRANCH, path);
    setDoc(mergeTranslation(source.current, decode(file.content))); setChanged(true); setRemoteLabel({ ai: '机器译文', translated: '翻译正式稿', proofread: '校对正式稿', draft: '远端草稿' }[stage]); setNotice('已载入' + { ai: '机器译文', translated: '翻译正式稿', proofread: '校对正式稿', draft: 'GitHub 草稿' }[stage] + '，并保存到此浏览器；此操作不会修改 GitHub 文件');
  }
  async function freshTask() {
    if (!wrapper.current || !task || !auth?.user) throw new Error('请登录并连接任务');
    const fresh = docFromIssue(await wrapper.current.getIssue(WORK_OWNER, WORK_REPO, task.number)); setTask(fresh); return fresh;
  }
  async function claim() {
    const fresh = await freshTask(); const track = fresh[role];
    if (track.state !== '待认领' && !sameWorkUser(track.user, auth!.user!.login)) throw new Error('此工序已被其他人认领');
    if (track.state === '完成') throw new Error('此工序已经完成');
    await applyTrack(wrapper.current!, fresh.number, role, { user: auth!.user!.login, state: '进行中' });
    const claimed: DocTask = { ...fresh, [role]: { user: auth!.user!.login, state: '进行中' } };
    setTask(claimed);
    try { await syncRecordTracks(wrapper.current!, scriptId, claimed.tr, claimed.pr); } catch (e) { throw new Error('任务已认领，但记录同步失败：' + message(e)); }
    setNotice('已认领' + (role === 'tr' ? '翻译' : '校对'));
  }
  const [lengthConfirmation, setLengthConfirmation] = useState(false);
  async function submit(complete: boolean, confirmed = false) {
    if (!doc || !wrapper.current) return;
    const contentB64 = encode(toCsvText(doc, { validateLineBreaks: true }));
    if (complete) { if (doc.data.some(r => !hasTranslation(r.trans))) throw new Error('还有未翻译的文本，请填写后再完成'); const errors = validateRowsHtmlTags(doc.data); if (errors.length) throw new Error('译文标签检查未通过：' + errors.join('；')); }
    if (complete && !confirmed && longLines(doc.data).length) { setLengthConfirmation(true); return; }
    setLengthConfirmation(false);
    const fresh = await freshTask(); const status = myStatusOf(fresh.tr, fresh.pr, auth!.user!.login, revising ? role : undefined);
    if (status.activeRole !== role) throw new Error(status.blockMsg || '请先认领此工序');
    const opts = { fileId: scriptId, role, sourcePath: fresh.aiPath, contentB64, operatorGithub: auth!.user!.login };
    if (complete) {
      const result = await completeStage(wrapper.current, { ...opts, baseRevision: baseRevision.current[role] });
      try { await applyTrack(wrapper.current, fresh.number, role, { user: auth!.user!.login, state: '完成' }); }
      catch (e) { setRemoteReady(false); throw new Error(`正式稿已保存（${result.commitSha.slice(0, 7)}），但任务状态同步失败：${message(e)}。请在 GitHub 修正状态，避免重复提交。`); }
      setTask({ ...fresh, [role]: { user: auth!.user!.login, state: '完成' } }); setNotice('正式稿已保存到 GitHub，对应工序已标记为完成'); setRemoteReady(false);
    } else { await saveDraft(wrapper.current, opts); setNotice('已保存到 GitHub 草稿；正式稿和任务完成状态未修改'); }
    setChanged(false);
  }
  const active = task && auth?.user ? myStatusOf(task.tr, task.pr, auth.user.login, revising ? role : undefined) : null;
  const voiceMap = useMemo(() => chapterVoiceMap(source.current, sourceHash, voices), [sourceHash, voices]);
  const updateTranslation = useCallback((index: number, trans: string) => {
    setDoc(d => d && ({ ...d, data: d.data.map((r, n) => n === index ? { ...r, trans } : r) }));
    setChanged(true);
  }, []);
  const playVoice = useCallback((audio: HTMLAudioElement) => {
    if (playingAudio.current !== audio) playingAudio.current?.pause();
    playingAudio.current = audio;
  }, []);
  function applySearch(query: string, empty: boolean) {
    if (!doc) return;
    // Keep row identities until the next search/filter action, even when translations change.
    const indices = query || empty ? new Set(doc.data.flatMap((row, i) =>
      (!empty || !hasTranslation(row.trans)) && (!query || [row.name, row.text, row.trans].some(t => t.includes(query))) ? [i] : []
    )) : null;
    setSearchResults({ query, indices });
  }
  const rows = doc?.data.map((row, i) => ({ row, i })).filter(({ i }) => !searchResults.indices || searchResults.indices.has(i));
  return <section className="work-editor" aria-label="剧情翻译编辑器"><header><h2>剧情文本</h2><Login auth={auth} refresh={refreshAuth} beforeLogin={saveBeforeLogin} /></header>
    {loadConfirmation && <ConfirmDialog title="替换当前译文？" confirmLabel="替换并载入" onCancel={() => setLoadConfirmation(null)} onConfirm={confirmLoad}>
      <p>{REMOTE_LOAD_LABELS[loadConfirmation]}会替换当前编辑内容，并覆盖此浏览器保存的草稿。需要保留当前内容，请先导出 CSV 备份。</p>
    </ConfirmDialog>}
    <div className="work-toolbar">
      <span>{remoteLabel} · {doc?.data.filter(r => hasTranslation(r.trans)).length || 0} / {doc?.data.length || 0}</span>
      <button disabled={!doc || busy} onClick={() => run(async () => { if (doc) download(toCsvText(doc, { validateLineBreaks: true }), scriptId + '.csv'); })}>导出 CSV</button>
      <button type="button" disabled={!doc || busy} onClick={() => importFile.current?.click()}>导入 CSV</button>
      <input ref={importFile} type="file" accept=".csv,text/csv" hidden disabled={!doc || busy} onChange={e => {
        const file = e.target.files?.[0];
        const original = source.current;
        e.target.value = '';
        if (file && original) run(async () => {
          setDoc(mergeTranslation(original, await file.text()));
          setChanged(true);
          setRemoteLabel('导入译文');
        });
      }} />
      <button disabled={!doc || busy} onClick={() => run(async () => { if (doc) { downloadFile(await exportTxt(scriptId, toCsvText(doc, { validateLineBreaks: true })), scriptId + '.txt'); setNotice('TXT 已导出；未翻译的台词保留原文'); } })}>导出 TXT</button>
      {draftAvailable && <button onClick={() => download(draftAvailable, scriptId + '-旧草稿.csv')}>下载旧草稿</button>}
    </div>
    {auth?.canCollaborate && <div className="work-collaboration"><div className="work-toolbar"><Select aria-label="协作工序" value={role} disabled={busy} onChange={e => { setRole(e.target.value as TrackKey); setRevising(false); setLengthConfirmation(false); }}><option value="tr">翻译</option><option value="pr">校对</option></Select>{remoteReady && task && <><button disabled={busy || !auth?.user || task[role].state !== '待认领'} onClick={() => run(claim)}>认领{role === 'tr' ? '翻译' : '校对'}</button>{task[role].state === '完成' && !revising && <button disabled={busy || !auth?.user} onClick={() => setRevising(true)}>修订{role === 'tr' ? '翻译' : '校对'}</button>}</>}<button disabled={busy || !doc || remoteReady} onClick={() => run(connect)}>{remoteReady ? '已连接任务' : '连接协作任务'}</button>{task && <a href={`https://github.com/${WORK_OWNER}/${WORK_REPO}/issues/${task.number}`} target="_blank" rel="noreferrer">任务 #{task.number}</a>}</div>
    {remoteReady && task && <><p>翻译：{task.tr.state} {displayWorkUser(task.tr.user) || '—'} / 校对：{task.pr.state} {displayWorkUser(task.pr.user) || '—'}</p><div className="work-toolbar">{(['ai', 'translated', 'proofread', 'draft'] as const).map(s => <button disabled={busy} key={s} onClick={() => changed ? setLoadConfirmation(s) : void run(() => loadStage(s))}>{REMOTE_LOAD_LABELS[s]}</button>)}</div>{active?.blocked && <p>{active.blockMsg}</p>}</>}
    </div>}{error && <p className="work-error" role="alert">{error}</p>}{notice && <p className="work-notice" role="status">{notice}</p>}{busy && <p role="status">正在处理…</p>}
    {voices?.source_sha256 && sourceHash && voices.source_sha256 !== sourceHash && <p className="work-notice">原文版本与语音索引不一致，请更新索引后播放。</p>}
    {doc ? <><div className="work-toolbar">
      <form className="work-editor-search" role="search" aria-label="剧情文本搜索" onSubmit={e => { e.preventDefault(); if (!composingSearch.current) applySearch(search.trim(), onlyEmpty); }}>
        <input type="search" enterKeyHint="search" aria-label="搜索台词" placeholder="搜索角色、原文或译文" value={search} onChange={e => setSearch(e.target.value)}
          onCompositionStart={() => { composingSearch.current = true; }} onCompositionEnd={() => { composingSearch.current = false; }}
          onKeyDown={e => { if (e.key === 'Enter' && (composingSearch.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229)) e.preventDefault(); }} />
      </form>
      <button aria-pressed={onlyEmpty} onClick={() => { const next = !onlyEmpty; setOnlyEmpty(next); applySearch(searchResults.query, next); }}>只看未翻译</button><span>编辑自动保存到此浏览器；上传需点击「保存 GitHub 草稿」</span>
    </div><div className="work-rows">{rows?.map(({ row, i }) => <EditorRow key={i} row={row} index={i} clips={voiceMap.get(i)?.clips} busy={busy} onChange={updateTranslation} onPlay={playVoice} />)}</div></> : !error && <p>正在读取原文…</p>}
    {doc && auth?.canCollaborate && ((remoteReady && task) || lengthConfirmation || error || busy) && <footer className="work-editor-actions">{remoteReady && task && <div className="work-toolbar"><button disabled={busy || active?.activeRole !== role} onClick={() => run(() => submit(false))}>保存 GitHub 草稿</button><button className="work-primary" disabled={busy || active?.activeRole !== role} onClick={() => run(() => submit(true))}>完成{role === 'tr' ? '翻译' : '校对'}</button></div>}    {lengthConfirmation && doc && <div className="work-length-confirm" role="alert">
      <strong>有 {longLines(doc.data).length} 行译文超过 21 字</strong>
      <p>{longLines(doc.data).map(w => `第 ${w.row} 条台词的第 ${w.line} 行（${w.length} 字）`).join('、')}</p>
      <div className="work-toolbar"><button disabled={busy} onClick={() => setLengthConfirmation(false)}>返回修改</button><button disabled={busy} onClick={() => run(() => submit(true, true))}>仍然提交</button></div>
    </div>}
{error && <p className="work-error" role="alert">{error}</p>}{busy && <p role="status">正在处理…</p>}</footer>}
  </section>;
}
