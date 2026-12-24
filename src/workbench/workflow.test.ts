import { completionStats } from './completion-stats';
import { docFromIssue, setAssigneeUsers } from './upstream/workflow';
import { cleanTranslation, csvText, editorText, hasTranslation, lineBreakMismatch, lineLengths, longLines, insertFormat, textBody, validateLineBreaks } from './text-format';
import test from 'node:test';
import assert from 'node:assert/strict';
import { Github } from './github';
import { extractInfoFromCsvText, toCsvText, mergeTranslation, setCsvTranslator } from './upstream/csv';
import { chapterVoiceMap } from './voice-map';
import { voiceSource } from './voice-bank';
import { completionPath, myStatusOf, validateRowsHtmlTags, saveDraft, completeStage, StaleRevisionError } from './upstream/workflow';
const csv='id,name,text,trans,extra\r\n000,A,"one,\ntwo",,keep\r\n000,A,second,,keep2\r\ninfo,test.txt,,,metadata\r\n译者,old,,,';
test('voice mapping follows CSV record positions and rejects stale or mismatched audio', () => {
 const source = extractInfoFromCsvText('id,name,text,trans\ninfo,test.txt,,\n000,A,same,\n000,A,same,\n译者,author,,');
 const line = {record_index: 3, text: 'same', speaker: 'A', clips: [{url: '/audio/second.flac', label: 'voice'}]};
 const voices = {source_sha256: 'source', lines: [line, {...line, record_index: 1}, {...line, record_index: 99}, {...line, record_index: 2, speaker: 'other'}]};
 assert.deepEqual([...chapterVoiceMap(source, 'source', voices)], [[1, line]]);
 assert.equal(chapterVoiceMap(source, 'updated', voices).size, 0);
 assert.equal(chapterVoiceMap(null, 'source', voices).size, 0);
});
test('CSV round trip preserves duplicate IDs, multiline cells and metadata without mutation',()=>{const d=extractInfoFromCsvText(csv);d.data[0].trans='中,文\n"引号"';const copy=JSON.stringify(d);const out=extractInfoFromCsvText(toCsvText(d));assert.equal(out.data.length,2);assert.equal(out.data[0].trans,'中,文\\n"引号"');assert.equal(out.records[2].extra,'metadata');assert.equal(JSON.stringify(d),copy);});
test('translation import rejects reordered duplicate IDs',()=>{const d=extractInfoFromCsvText(csv);const swapped={...d,data:[d.data[1],d.data[0]]}; const wrong=toCsvText(d).replace('second','changed');assert.throws(()=>mergeTranslation(d,wrong),/不一致/);assert.equal(swapped.data[0].id,swapped.data[1].id);});
test('translator with commas and newline is escaped correctly',()=>{assert.equal(extractInfoFromCsvText(setCsvTranslator(csv,'a,\nb')).translator,'a,\nb');});
test('stage path and proofread prerequisite retained',()=>{assert.equal(completionPath('', 'adv_dear_hski_001','tr'),'translated_csv/adv/dear/hski/001.csv');assert.equal(myStatusOf({user:'other',state:'进行中'},{user:'me',state:'进行中'},'me','pr').blocked,true);});
test('unbalanced translation markup rejected',()=>assert.ok(validateRowsHtmlTags([{id:'0',text:'a',trans:'<b>a'}]).length));
const b64=(s:string)=>Buffer.from(s).toString('base64');
function fake(record: object) { let written: {path:string;content:string|null}[]=[];return {get written(){return written;},async getContent(_a:string,_b:string,_c:string,path:string){if(path.startsWith('records/'))return {content:b64(JSON.stringify(record))};throw {response:{status:404}};},async commitFiles(_a:string,_b:string,_c:string,_m:string,files: typeof written){written=files;return 'commit';}}; }
test('draft writes CSV and record in a single commit without completing track',async()=>{const w=fake({translation:{revision:3,state:'进行中'},artifacts:{}});await saveDraft(w,{fileId:'test',role:'tr',sourcePath:'',contentB64:b64(csv),operatorGithub:'me'});assert.equal(w.written.length,2);const record=JSON.parse(Buffer.from(w.written[1].content!,'base64').toString());assert.equal(record.translation.state,'进行中');assert.equal(record.translation.revision,3);assert.equal(record.artifacts.translation_draft.based_on_revision,3);});
test('completion rejects stale revision before any commit',async()=>{const w=fake({translation:{revision:4},artifacts:{}});await assert.rejects(()=>completeStage(w,{fileId:'test',role:'tr',sourcePath:'',contentB64:b64(csv),operatorGithub:'me',baseRevision:3}),StaleRevisionError);assert.equal(w.written.length,0);});

test('completion commits formal CSV and incremented record together',async()=>{const w=fake({translation:{revision:1,state:'进行中'},proofread:{revision:0},artifacts:{}});const result=await completeStage(w,{fileId:'test',role:'tr',sourcePath:'',contentB64:b64(csv),operatorGithub:'me',baseRevision:1});assert.equal(result.commitSha,'commit');assert.ok(w.written.some(f=>f.path==='translated_csv/test.csv'));const record=JSON.parse(Buffer.from(w.written.find(f=>f.path==='records/test.json')!.content!,'base64').toString());assert.equal(record.translation.revision,2);assert.equal(record.translation.state,'完成');});

test('editor line breaks serialize as literal backslash-n without changing source',()=>{assert.equal(csvText('甲\n乙\r\n丙'), '甲\\n乙\\n丙');assert.equal(editorText('甲\\n乙'), '甲\n乙');const d=extractInfoFromCsvText(csv);d.data[0].trans='甲\n乙';const out=extractInfoFromCsvText(toCsvText(d));assert.equal(out.data[0].trans,'甲\\n乙');assert.equal(out.data[0].text,d.data[0].text);});
test('trailing empty lines do not affect visible counts or body newline validation', () => {
 for (const ending of ['\\n', '\\n\\n', '\n\n', '\r\n\r\n', '\r', '\n \t\n　']) {
  const source = '原文\\n正文' + ending;
  assert.equal(textBody(source), '原文\n正文');
  assert.deepEqual(lineLengths('启明星' + ending), [3]);
  assert.equal(lineBreakMismatch(source, '译文\n第二行\n'), null);
  assert.equal(cleanTranslation('译文\n第二行' + ending), '译文\\n第二行');
 }
 assert.deepEqual(lineLengths('<r\\=Prima Stella>启明星</r>\\n\\n'), [3]);
 assert.deepEqual(lineLengths('甲\\n\\n乙\\n'), [1, 0, 1]);
 assert.equal(lineBreakMismatch('原文\\n\\n正文\\n', '译文\\n第二行\\n\\n'), null);
 assert.equal(lineBreakMismatch('原文\\n正文\\n', '译文\\n'), null);
 assert.deepEqual(lineBreakMismatch('原文\\n', '译文\\n第二行'), { expected: 0, actual: 1 });
 assert.equal(cleanTranslation('  译文 \n\n'), '  译文 ');
 for (const empty of ['', '\\n\\n', '\n \t\r\n']) {
  assert.equal(hasTranslation(empty), false);
  assert.equal(cleanTranslation(empty), '');
  assert.equal(lineBreakMismatch('原文\\n正文', empty), null);
 }
});
const newlineCsv = 'id,name,text,trans,extra\r\n000,A,原文\\n正文\\n\\n,译文\\n第二行\\n\\n,keep\r\n001,B,未訳\\n,\\n\\n,keep2\r\ninfo,test.txt,,,metadata\r\n译者,old,,,';
test('browser drafts preserve unfinished newlines while output cleans only translations', () => {
 const doc = extractInfoFromCsvText(newlineCsv), before = JSON.stringify(doc);
 const draft = toCsvText(doc, { preserveTrailingNewlines: true });
 const restored = mergeTranslation(doc, draft);
 assert.deepEqual(restored.data, doc.data);
 const output = extractInfoFromCsvText(toCsvText(doc, { validateLineBreaks: true }));
 assert.deepEqual(output.data.map(row => row.trans), ['译文\\n第二行', '']);
 assert.deepEqual(output.data.map(row => row.text), doc.data.map(row => row.text));
 assert.equal(output.records[2].extra, 'metadata');
 assert.equal(output.translator, 'old');
 assert.equal(JSON.stringify(doc), before);
 doc.data[0].trans = '译文\\n\\n';
 assert.equal(extractInfoFromCsvText(toCsvText(doc, { validateLineBreaks: true })).data[0].trans, '译文');
 assert.doesNotThrow(() => validateLineBreaks(doc.data));
 doc.data[0].trans = '译文\\n第二行\\n第三行\\n';
 assert.throws(() => toCsvText(doc, { validateLineBreaks: true }), /第 1 条.*原文 2 行，译文 3 行/);
 assert.doesNotThrow(() => toCsvText(doc, { preserveTrailingNewlines: true }));
 assert.throws(() => validateLineBreaks(doc.data), /译文行数超过原文/);
});
test('GitHub draft and both completion roles accept fewer translated lines and normalize before writing', async t => {
 t.mock.method(globalThis, 'fetch', async () => { throw new Error('No external TXT fetch in this test'); });
 const doc = extractInfoFromCsvText(newlineCsv);
 doc.data[0].trans = '合并译文\\n\\n';
 doc.data[1].trans = '翻译\\n\\n';
 const contentB64 = b64(toCsvText(doc, { preserveTrailingNewlines: true }));
 for (const role of ['tr', 'pr'] as const) {
  for (const complete of [false, true]) {
   const w = fake({ translation: { revision: 0, state: '完成', display_id: '原译者' }, proofread: { revision: 0 }, artifacts: {} });
   const opts = { fileId: 'test', role, sourcePath: '', contentB64, operatorGithub: 'me', baseRevision: 0 };
   if (complete) await completeStage(w, opts); else await saveDraft(w, opts);
   const file = w.written.find(f => f.path.endsWith('/test.csv'))!;
   const output = extractInfoFromCsvText(Buffer.from(file.content!, 'base64').toString());
   assert.deepEqual(output.data.map(row => row.trans), ['合并译文', '翻译']);
   assert.deepEqual(output.data.map(row => row.text), doc.data.map(row => row.text));
   assert.equal(output.records[2].extra, 'metadata');
  }
 }
});
test('GitHub writes refuse translations exceeding source line count without writing any files', async () => {
 const doc = extractInfoFromCsvText(newlineCsv);
 doc.data[0].trans = '译文\\n第二行\\n第三行\\n';
 const contentB64 = b64(toCsvText(doc, { preserveTrailingNewlines: true }));
 for (const complete of [false, true]) {
  const w = fake({ translation: { revision: 0 }, artifacts: {} });
  const opts = { fileId: 'test', role: 'tr' as const, sourcePath: '', contentB64, operatorGithub: 'me', baseRevision: 0 };
  await assert.rejects(() => complete ? completeStage(w, opts) : saveDraft(w, opts), /译文行数超过原文/);
  assert.equal(w.written.length, 0);
 }
});
test('joining source lines still warns when the translated line exceeds 21 characters', () => {
 const source = '原文\\n正文\\n';
 for (const length of [21, 22]) {
  const trans = '字'.repeat(length) + '\\n\\n';
  assert.equal(lineBreakMismatch(source, trans), null);
  assert.deepEqual(longLines([{ text: source, trans }]), length === 21 ? [] : [{ row: 1, line: 1, length: 22 }]);
 }
});
test('length limit excludes formatting and ruby annotations, counts punctuation and Unicode',()=>{assert.deepEqual(lineLengths('<em\\=>文字</em>『<r\\=Prima Stella>启明星</r>』\\n你好！'),[7,3]);assert.equal(longLines([{text:'原文\\n正文',trans:'字'.repeat(21)}]).length,0);assert.deepEqual(longLines([{text:'原文\\n正文',trans:'字'.repeat(22)+'\\n短句'}]),[{row:1,line:1,length:22}]);assert.deepEqual(lineLengths('😀'),[1]);});
test('single-line sources skip length warnings while keeping source line-count validation', () => {
 const trans = '字'.repeat(30);
 for (const ending of ['', '\\n', '\\n\\n', '\n\n', '\r\n', '\n \t\n　']) {
  const source = '原文' + ending;
  assert.deepEqual(longLines([{ text: source, trans }]), []);
  assert.deepEqual(lineLengths(trans), [30]);
  assert.equal(lineBreakMismatch(source, trans), null);
  assert.deepEqual(lineBreakMismatch(source, trans + '\\n第二行'), { expected: 0, actual: 1 });
 }
 assert.deepEqual(longLines([
  { text: '单行\\n', trans },
  { text: '原文\\n正文', trans: '短句\\n' + trans },
  { text: '首行\n\n末行', trans },
 ]), [{ row: 2, line: 2, length: 30 }, { row: 3, line: 1, length: 30 }]);
});
test('format wraps selected text and returns editable selection',()=>{const em=insertFormat('前文字后',1,3,'em');assert.equal(em.text,'前<em\\=>文字</em>后');assert.equal(em.text.slice(em.start,em.end),'文字');assert.equal(insertFormat('启明星',0,3,'ruby','Prima Stella').text,'<r\\=Prima Stella>启明星</r>');assert.equal(insertFormat('',0,0,'em').text,'<em\\=>文字</em>');assert.throws(()=>insertFormat('',0,0,'ruby','a>b'));});

test('completion stats merge aliases, ignore unfinished tracks and deduplicate chapters',()=>{setAssigneeUsers({alice:{github:'AliceGH',qq:'123'}});const make=(number:number,title:string,tr:string,pr:string)=>docFromIssue({number,title,updated_at:'2026-01-01',body:`<!-- tr:${tr} -->\n<!-- pr:${pr} -->`});const a=make(1,'story1','qq-123:完成','AliceGH:完成');const stats=completionStats([a,a,make(2,'story2','alice:完成','bob:进行中'),make(3,'story3',':完成','bob:完成')]);assert.deepEqual(stats.find(s=>s.id==='alicegh'),{id:'alicegh',name:'alice',translation:2,proofread:1,total:3,chapters:2});assert.equal(stats.find(s=>s.id==='bob')?.total,1);assert.equal(stats.length,2);setAssigneeUsers({});});

// Personal display IDs must not replace the authentication identity written to tasks.
import { displayWorkUser, findWorkUser, sameWorkUser, canonicalOperator } from './upstream/workflow';
test('user directory resolves personal ID, GitHub case and QQ aliases',()=>{
 setAssigneeUsers({'病毒':{github:'kitsurato',qq:'12345'},'QQ成员':{github:'',qq:'67890'}});
 for(const value of ['病毒','kitsurato','KITSURATO','qq-12345','12345'])assert.equal(displayWorkUser(value),'病毒');
 assert.equal(displayWorkUser('qq-67890'),'QQ成员');assert.equal(displayWorkUser(''), '');assert.equal(findWorkUser(''),undefined);
 assert.equal(displayWorkUser('unknown'),'unknown');assert.ok(sameWorkUser('qq-12345','kitsurato'));assert.equal(canonicalOperator('病毒'),'kitsurato');
 const task=docFromIssue({number:1,title:'test',body:'<!-- tr:qq-12345:完成 -->\n<!-- pr:kitsurato:完成 -->'});assert.equal(completionStats([task])[0].total,2);assert.equal(completionStats([task])[0].name,'病毒');
 setAssigneeUsers({a:{github:'duplicate'},b:{github:'DUPLICATE'}});assert.equal(findWorkUser('duplicate'),undefined);setAssigneeUsers({});
});

import { buildChineseTxt } from './upstream/workflow';
test('proofread TXT uses occurrence matching and preserves name dictionary behavior',()=>{
 const raw='[message text=同文 name=A]\n[message text=同文 name=A]';
 const rows=[{id:'0000000000000',name:'A',text:'同文',trans:'第一句'},{id:'0000000000000',name:'A',text:'同文',trans:'第二句'}];
 assert.equal(buildChineseTxt(raw,rows,{A:'甲'}),'[message text=第一句 name=甲]\n[message text=第二句 name=甲]');
 assert.throws(()=>buildChineseTxt(raw,rows.slice(0,1),{}),/不一致/);
});

import { applyTrack } from './upstream/workflow';
test('batch claim rechecks the latest track and never reopens a completed or owned task',async()=>{
 for(const state of ['进行中','完成']) {
  let writes=0;
  const w={getIssue:async()=>({body:`<!-- tr:other:${state} -->\n<!-- pr::待认领 -->`}),updateIssue:async()=>{writes++;}};
  await assert.rejects(()=>applyTrack(w,1,'tr',{user:'me',state:'进行中'},true),/不再待认领/);
  assert.equal(writes,0);
 }
});
test('batch claim preserves the other workflow track',async()=>{
 let update={body:'',state:''};
 const w={getIssue:async()=>({body:'<!-- tr::待认领 -->\n<!-- pr:reviewer:进行中 -->'}),updateIssue:async(_o:string,_r:string,_n:number,p:typeof update)=>{update=p;}};
 await applyTrack(w,1,'tr',{user:'me',state:'进行中'},true);
 assert.match(update.body,/tr:me:进行中/);assert.match(update.body,/pr:reviewer:进行中/);assert.equal(update.state,'open');
});

test('GitHub adapter authenticates content and issue reads with the current CSRF token',async t=>{
 const kinds:string[]=[];
 t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
  assert.equal(url,'/api/github/read');assert.equal(options.method,'POST');
  assert.equal(new Headers(options.headers).get('X-CSRF-Token'),'csrf-current');
  const input=JSON.parse(String(options.body));kinds.push(input.kind);
  return Response.json(input.kind==='content'?{sha:'file-sha',content:'e30='}:{number:1,title:'story',body:'',updated_at:'now'});
 });
 const w=new Github({canCollaborate:true,configured:true,user:{login:'writer',name:'Writer'},csrf:'csrf-current',work:{owner:'owner',repo:'work',branch:'main'}});
 await w.getContent('owner','work','main','users.json');await w.getIssue('owner','work',1);
 assert.deepEqual(kinds,['content','issue']);assert.equal(w.baseline.get('users.json'),'file-sha');assert.equal(w.issues.get(1)?.title,'story');
});

import { completionTranslator } from './upstream/workflow';
test('translation completion signs with the users.json display ID',async()=>{
 const w=fake({translation:{revision:0}}), read=w.getContent;
 w.getContent=async(a,b,c,path)=>path==='users.json'?{content:b64(JSON.stringify({'个人名字':{github:'Me'}}))}:read(a,b,c,path);
 await completeStage(w,{fileId:'test',role:'tr',sourcePath:'',contentB64:b64(csv),operatorGithub:'me',baseRevision:0});
 const file=w.written.find(f=>f.path==='translated_csv/test.csv')!;
 assert.equal(extractInfoFromCsvText(Buffer.from(file.content!,'base64').toString()).translator,'翻译：个人名字');
});
test('proofreading preserves formal translator over imported attribution and records',async()=>{
 const w={getContent:async()=>({content:b64(setCsvTranslator(csv,'原译者'))})};
 assert.equal(await completionTranslator(w,{role:'pr',sourcePath:'',fileId:'test',contentB64:b64(csv)},{translation:{display_id:'其他署名'}},'校对者'),'原译者');
});
test('legacy proofreading falls back to original translator record or CSV, never reviewer',async()=>{
 const opts={role:'pr' as const,sourcePath:'',fileId:'test',contentB64:b64(csv)};
 assert.equal(await completionTranslator(fake({}),opts,{translation:{display_id:'记录译者'}},'校对者'),'记录译者');
 assert.equal(await completionTranslator(fake({}),opts,{},'校对者'),'old');
 assert.equal(await completionTranslator(fake({}),opts,{direct_machine_proofread:true},'校对者'),'校对者');
 await assert.rejects(()=>completionTranslator({getContent:async()=>{throw {response:{status:500}};}},opts,{},'校对者'));
});

import { originalTranslator, completionCredit } from './upstream/workflow';
test('single-row credits preserve legacy names and replace reviewer without duplication',()=>{
 assert.equal(originalTranslator('原译者'),'原译者');
 assert.equal(originalTranslator('翻译：原译者；校对：旧校对'),'原译者');
 assert.equal(completionCredit(originalTranslator('翻译：原译者；校对：旧校对'),'新校对'),'翻译：原译者；校对：新校对');
 const signed=setCsvTranslator(csv,'翻译：原译者；校对：新校对');
 const out=extractInfoFromCsvText(toCsvText(mergeTranslation(extractInfoFromCsvText(csv),signed)));
 assert.equal(out.translator,'翻译：原译者；校对：新校对');
 assert.equal(out.records.filter(r=>r.id==='译者').length,1);assert.equal(out.records.some(r=>r.id==='校对'),false);assert.equal(out.data.length,2);
});
test('proofread completion credits translator and reviewer in the existing row',async(t)=>{
 t.mock.method(globalThis,'fetch',async()=>{throw new Error('No external TXT fetch in this test');});
 const w=fake({translation:{revision:1,state:'完成',display_id:'原译者'},proofread:{revision:0}}),read=w.getContent;
 w.getContent=async(a,b,c,path)=>path==='users.json'?{content:b64(JSON.stringify({'校对名字':{github:'reviewer'}}))}:path==='translated_csv/test.csv'?{content:b64(setCsvTranslator(csv,'翻译：原译者'))}:read(a,b,c,path);
 await completeStage(w,{fileId:'test',role:'pr',sourcePath:'',contentB64:b64(csv),operatorGithub:'reviewer',baseRevision:0});
 const output=extractInfoFromCsvText(Buffer.from(w.written.find(f=>f.path==='proofread_csv/test.csv')!.content!,'base64').toString());
 assert.equal(output.translator,'翻译：原译者；校对：校对名字');assert.equal(output.records.some(r=>r.id==='校对'),false);
 const record=JSON.parse(Buffer.from(w.written.find(f=>f.path==='records/test.json')!.content!,'base64').toString());
 assert.equal(record.translation.display_id,'原译者');assert.equal(record.proofread.display_id,'校对名字');
});

import { groupUpdates, pendingStoryKey, type TextUpdate } from '../text-updates';
import { officialProfile } from '../official-profiles';
test('indexed official profiles override rollout defaults, including explicitly absent photos and profiles',()=>{
 const previous=officialProfile({id:'hski'});
 assert.ok(previous?.photo);assert.ok(previous.voices.length);
 const indexed={...previous,photo:null,voices:[],introduction:'New indexed profile'};
 assert.equal(officialProfile({id:'hski',official_profile:indexed}),indexed);
 assert.equal(officialProfile({id:'hski',official_profile:null}),null);
 assert.equal(officialProfile({id:'new-character'}),null);
});
const updateRow=(id:string,more:Partial<TextUpdate>={}):TextUpdate=>({script_id:id,entry_id:id,title:'名称待补全',group_title:null,category_id:'event.story',character_ids:[],pending:true,images:[],csv_path:'CSV/'+id+'.csv',line_count:1,updated_at:1,change_kind:'added',commit:null,...more});
test('text updates group recognized pending chapters without merging unrelated scripts or characters',()=>{
 const row=updateRow;
 const groups=groupUpdates([row('adv_event_030_main-02'),row('adv_event_030_main-01'),row('adv_event_031_main-01'),row('unknown_01'),row('unknown_02')]);
 assert.equal(groups.length,4);assert.deepEqual(groups[0].items.map(r=>r.script_id),['adv_event_030_main-01','adv_event_030_main-02']);
 assert.equal(groupUpdates([row('a',{pending:false,group_title:'同名',character_ids:['hski']}),row('b',{pending:false,group_title:'同名',character_ids:['hume']})]).length,2);
 assert.equal(groupUpdates([row('a',{pending:false,group_id:'one',group_title:'同名'}),row('b',{pending:false,group_id:'two',group_title:'同名'})]).length,2);
});

test('TOPS updates keep the event chapter order and separate script variants',()=>{
 const rows=['introduction-01','op-01','lesson-choice-a','lesson-choice-b','setup-a','end-normal-01','end-failure-01']
   .map((suffix,order)=>updateRow('adv_event_refine_'+suffix,{order,pending:false,group_id:'HelpCategory:help-refine',group_title:'TOPS'}));
 const groups=groupUpdates([...rows].reverse());
 assert.equal(groups.length,1);
 assert.deepEqual(groups[0].items,rows);
});

test('one UNIT or tutorial group can span multiple characters in chapter order',()=>{
 for(const category_id of ['event.story','other.tutorial']){
  const row=(id:string,order:number,character_ids:string[])=>updateRow(id,{
   category_id,order,character_ids,pending:false,group_id:'shared',group_title:'共通',
  });
  const rows=[row('intro',1,['atbm','amao']),row('04',2,['atbm']),row('01',3,['amao'])];
  const groups=groupUpdates([rows[2],rows[0],rows[1],rows[0]]);
  assert.equal(groups.length,1);
  assert.deepEqual(groups[0].items,rows);
 }
 const separate=['atbm','amao'].map(id=>updateRow(id,{
  category_id:'character.dearness',character_ids:[id],pending:false,group_id:'step4',
 }));
 assert.equal(groupUpdates(separate).length,2);
});

test('pending character chapters fold by known filename family, preserving character, mode and story type',()=>{
 const families=[
  ['adv_dear_fktn',['adv_dear_fktn_025','adv_dear_fktn_037-01']],
  ['adv_dear_hkne-horizontal',['adv_dear_hkne_000-01-horizontal','adv_dear_hkne_000-02-horizontal']],
  ['adv_pstory_002_fktn',['adv_pstory_002_fktn_opening-normal-02','adv_pstory_002_fktn_after-audition-final-normal-01']],
  ['adv_pgrowth_001_fktn',['adv_pgrowth_001_fktn_01','adv_pgrowth_001_fktn_02']],
  ['adv_pevent_001_fktn_school',['adv_pevent_001_fktn_school_004','adv_pevent_001_fktn_school_010']],
  ['adv_pevent_002_fktn_sales',['adv_pevent_002_fktn_sales_3-006-01','adv_pevent_002_fktn_sales_4-002-02']],
  ['adv_pevent_003_fktn_activity',['adv_pevent_003_fktn_activity_021','adv_pevent_003_fktn_activity_022']],
  ['adv_live_fktn_001',['adv_live_fktn_001_start-02-01','adv_live_fktn_001_end-01-01']],
 ] as const;
 for(const [key,ids] of families){
  assert.deepEqual(ids.map(pendingStoryKey),[key,key]);
  assert.equal(groupUpdates(ids.map(id=>updateRow(id))).length,1);
 }
 const separate=['adv_dear_hkne_001','adv_dear_hkne_000-01-horizontal','adv_dear_fktn_001',
  'adv_pstory_001_fktn_opening-normal-01','adv_pstory_002_fktn_opening-normal-01',
  'adv_pevent_001_fktn_school_001','adv_pevent_001_fktn_activity_001','adv_pevent_001_amao_school_001',
  'adv_pevent_001_fktn_unknown_001','adv_pevent_001_fktn_unknown_002'];
 assert.equal(groupUpdates(separate.map(id=>updateRow(id))).length,separate.length);
});

test('formal update groups override filename hints and pending groups retain character names',()=>{
 const ids=['adv_dear_hkne_000-01-horizontal','adv_dear_hkne_000-02-horizontal'];
 const pending=groupUpdates(ids.map(id=>updateRow(id,{category_id:'character.dearness',character_ids:['hkne']})));
 assert.equal(pending.length,1);assert.deepEqual(pending[0].character_ids,['hkne']);
 const linked=groupUpdates(ids.map((id,i)=>updateRow(id,{pending:false,category_id:'event.story',character_ids:['hkne'],group_id:'event:'+i,group_title:'正式活动 '+i})));
 assert.equal(linked.length,2);assert.equal(linked[0].title,'正式活动 0');
 assert.equal(linked[0].items[0].category_id,'event.story');
 assert.equal(groupUpdates([pending[0].items[0],linked[0].items[0]]).length,2);
});

import { taskDatePages } from './date-pages';
test('task date pages use creation date in Shanghai, keep entire days, and preserve in-day order', () => {
 const issue = (number: number, created_at: string) => docFromIssue({number, title: 'adv_' + number, body: '', created_at, updated_at: '2030-01-01T00:00:00Z'});
 const tasks = Array.from({length: 30}, (_, i) => issue(i, '2026-09-29T16:00:00Z'));
 const pages = taskDatePages([issue(100,'2026-09-29T15:59:59Z'), ...tasks, issue(101, '')]);
 assert.deepEqual(pages.map(page => page.date), ['2026-09-30','2026-09-29','日期未知']);
 assert.equal(pages[0].tasks.length,30);
 assert.deepEqual(pages[0].tasks.map(task => task.number),tasks.map(task => task.number));
 assert.equal(taskDatePages([]).length,0);
});

const cue = { url: '/audio/bank.acb', label: 'voice', offset: 1, length: 3, bank_size: 7 };
const fakeDecode = async (bytes: Uint8Array) => new Blob([new Uint8Array(bytes)]);
test('voice playback requests exact ranges, handles full banks and caches per cue', async t => {
  const { signal } = new AbortController();
  const requests: string[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    assert.equal(url, cue.url);
    assert.equal(init.signal, signal);
    requests.push(new Headers(init.headers).get('Range')!);
    if (requests.length === 1) return new Response('abc', {status: 206, headers: {'Content-Range':'bytes 1-3/7'}});
    return new Response('0abcdef', {headers: {'Content-Length':'7'}});
  });
  const legacy = {url: '/audio/legacy.flac', label: 'voice'};
  assert.equal(voiceSource(legacy, signal, fakeDecode), legacy.url);
  const first = await voiceSource(cue, signal, fakeDecode);
  assert.ok(first instanceof Blob);
  assert.equal(await first.text(), 'abc');
  assert.equal(await voiceSource(cue, signal, fakeDecode), first);
  const next = await voiceSource({...cue, offset: 4}, signal, fakeDecode);
  assert.ok(next instanceof Blob);
  assert.equal(await next.text(), 'def');
  assert.deepEqual(requests, ['bytes=1-3', 'bytes=4-6']);
});
test('hidden Content-Range retries only the hashed media path through the same origin', async t => {
  const path = '/media/' + 'a'.repeat(64) + '/voice-large.acb';
  const url = 'https://assets.example.org/project' + path;
  const requests: string[] = [];
  t.mock.method(globalThis, 'fetch', async (target: string, init: RequestInit) => {
    requests.push(target);
    assert.equal(new Headers(init.headers).get('Range'), 'bytes=1-3');
    return target === url ? new Response('bad', {status:206}) :
      new Response('abc', {status:206, headers:{'Content-Range':'bytes 1-3/7'}});
  });
  const clip = await voiceSource({...cue, url}, new AbortController().signal, fakeDecode);
  assert.ok(clip instanceof Blob);
  assert.equal(await clip.text(), 'abc');
  assert.deepEqual(requests, [url, path]);
});
test('invalid indexes, wrong ranges, failed or cancelled reads cannot populate the voice cache', async t => {
  const clip = {...cue, url: '/audio/other.acb'};
  const request = new AbortController();
  const responses = [
    new Response('bad', {status: 416}),
    new Response('bad', {status: 206, headers: {'Content-Range': 'bytes 0-2/7'}}),
    new Response('abc', {status: 206, headers: {'Content-Range': 'bytes 1-3/8'}}),
    new Response('short'), new Response('oversize'),
    new Response('0abcdef'), new Response('0abcdef'),
  ];
  t.mock.method(globalThis, 'fetch', async () => responses.shift());
  const load = async (item = clip) => voiceSource(item, request.signal, fakeDecode);
  await assert.rejects(load({...clip, length: 0}), /index/);
  await assert.rejects(load({...clip, offset: 5}), /index/);
  for (let i = 0; i < 5; i++) await assert.rejects(load(), /voice/);
  await assert.rejects(async () => voiceSource(clip, request.signal, async bytes => {
    request.abort();
    return fakeDecode(bytes);
  }), {name: 'AbortError'});
  assert.ok(await voiceSource(clip, new AbortController().signal, fakeDecode) instanceof Blob);
  assert.equal(responses.length, 0);
});
test('decoded voice cache evicts least recently used cues and ignores oversized output', async t => {
  const signal = new AbortController().signal;
  let reads = 0;
  t.mock.method(globalThis, 'fetch', async () => { reads++; return new Response('0abcdef'); });
  const load = (id: number) => voiceSource({...cue, url: '/audio/cache-' + id + '.acb'}, signal, fakeDecode);
  for (let i = 0; i < 16; i++) await load(i);
  await load(0);
  await load(16);
  await load(0);
  assert.equal(reads, 17);
  await load(1);
  assert.equal(reads, 18);
  const large = {...cue, url: '/audio/long.acb'};
  const oversized = new Blob([new Uint8Array(16 * 1024 * 1024 + 1)]);
  await voiceSource(large, signal, async () => oversized);
  await voiceSource(large, signal, fakeDecode);
  assert.equal(reads, 20);
});
