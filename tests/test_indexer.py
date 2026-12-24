import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from index.builder import CatalogBuilder, REQUIRED_TABLES, validate_catalog
from index.io import Snapshot, atomic_write


class IndexerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.master = self.root / 'master'
        self.stories = self.root / 'stories'
        self.master.mkdir()
        (self.stories / 'CSV').mkdir(parents=True)
        for name in REQUIRED_TABLES:
            self.table(name, [])
        self.table('Character', [{'id': 'test', 'firstName': '試験', 'isPlayable': True}])
        self.table('Story', [self.story('story-1', 'adv_sample')])
        self.csv('adv_sample')

    def table(self, name, rows):
        (self.master / (name + '.yaml')).write_text(yaml.safe_dump(rows, allow_unicode=True))

    def csv(self, asset, texts=(('1', '試験', '原文', ''),), folder=''):
        directory = self.stories / 'CSV' / folder
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / (asset + '.csv')).open('w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['id', 'name', 'text', 'trans'])
            writer.writerows(texts)

    def story(self, sid, asset, **kw):
        return {'id': sid, 'advAssetId': asset, 'title': '話', 'type': 'StoryType_Main', **kw}

    def build(self):
        return CatalogBuilder(self.master, self.stories).build()

    def web_output(self, catalog):
        from index.io import digest
        from index.web_export import build
        for table in ('CharacterDetail', 'CharacterColor'):
            self.table(table, [])
        source = self.root / 'catalog.json'
        atomic_write(source, catalog)
        assets, voices = self.root / 'assets.json', self.root / 'voices.json'
        atomic_write(assets, {'images': []})
        atomic_write(voices, {'sources': {'catalog_sha256': digest(source.read_bytes())}, 'scripts': []})
        info = build(source, self.master, assets, voices, self.root / 'web')
        return self.root / 'web/builds' / info['build_id']

    def test_unit_event_flattens_sides_in_master_order_without_losing_sources(self):
        self.table('Character', [{'id': c, 'firstName': c} for c in ('a', 'b')])
        self.table('StoryEvent', [{'id': 'unit', 'title': '乖轟', 'storyEventType': 'StoryEventType_UnitStory',
                                   'storyGroupId': '', 'unitStoryGroupIds': ['b', 'a']}])
        self.table('StoryGroup', [
            {'id': c, 'title': 'Side ' + c, 'storyType': 'StoryType_StoryEvent', 'storyEventId': 'unit',
             'characterId': c, 'storyIds': ['shared', c], 'order': i} for i, c in enumerate(('a', 'b'))])
        self.table('Story', [self.story(s, asset, type='StoryType_StoryEvent', title=s, order=1)
                             for s, asset in [('shared', 'adv_sample'), ('a', 'adv_01'), ('b', 'adv_02')]])
        self.csv('adv_01')
        self.csv('adv_02')
        catalog = self.build()
        self.assertEqual([m['position'] for m in catalog['memberships'] if m['group_id'] == 'StoryEvent:unit'],
                         [0, 1, 2])
        self.assertTrue(all(g['parent_id'] == 'StoryEvent:unit' for g in catalog['groups']
                            if g['kind'] == 'story_group'))
        web = self.web_output(catalog)
        rows = json.loads((web / 'lists/event.json').read_text())
        self.assertEqual([r['title'] for r in rows], ['shared', 'b', 'a'])
        self.assertEqual([r['character_ids'] for r in rows], [['a', 'b'], ['b'], ['a']])
        updates = json.loads((web / 'updates.json').read_text())['items']
        chapters = json.loads((web / 'chapters/adv_01.json').read_text())['entries']
        self.assertEqual({(r['group_id'], r['group_title']) for r in rows + updates + chapters},
                         {('StoryEvent:unit', '乖轟')})

    def test_known_supplements_resolve_without_claiming_future_or_explicit_stories(self):
        self.table('HelpCategory', [{'id': 'help-highscore', 'name': '強化月間'}, {'id': 'help-tower', 'name': '道'}])
        self.table('ProduceHighScore', [{'name': '強化月間', 'produceHighScoreEventType': 'ProduceHighScoreEventType_Normal',
                                         'bannerAssetId': 'img_general_event_test-banner'}])
        self.table('ProduceGroup', [{'id': 'produce_group-002', 'name': 'NEXT IDOL AUDITION',
                                     'type': 'ProduceType_NextIdolAudition'}])
        self.table('Character', [{'id': 'test', 'firstName': '試験'}])
        self.table('IdolCard', [{'id': 'starter', 'characterId': 'test'}])
        self.table('TutorialProduce', [{'tutorialType': 'TutorialType_GameStart', 'idolCardId': 'starter'}])
        prefix = 'adv_tutorial_first_'
        self.table('Tutorial', [{'tutorialType': 'TutorialType_GameStart', 'step': 1, 'subStep': 1,
                                 'idolCardId': '', 'advAssetId': prefix + 'cmmn-00', 'title': '公式'}])
        self.table('AssetDownload', [{'id': prefix + 'test-01.txt'}])
        high = 'adv_event_highscore_introduction-'
        sales = 'adv_pevent_002_cmmn_sales_001'
        future = {high + '03', 'adv_tower-002', prefix + 'test-04', prefix + 'unknown-01', 'adv_pevent_002_cmmn_sales_002'}
        for asset in [high + '01', high + '02', 'adv_tower-001', sales, *future,
                      *(prefix + name for name in ['cmmn-00', 'cmmn-06', 'cmmn-07', 'test-01', 'test-02', 'test-03'])]:
            self.csv(asset)
        catalog = self.build()
        self.assertIn('AssetDownload:' + prefix + 'test-01.txt', next(
            s['source_record_ids'] for s in catalog['scripts'] if s['id'] == prefix + 'test-01'))
        self.assertEqual(next(g['image_asset_id'] for g in catalog['groups'] if g['id'] == 'HelpCategory:help-highscore'),
                         'img_general_event_test-banner')
        web = self.web_output(catalog)
        feed = json.loads((web / 'updates.json').read_text())['items']
        self.assertEqual({r['script_id'] for r in feed if r['pending']}, future)
        rows = {r['script_id']: r for r in feed}
        self.assertEqual([rows[high + n]['group_title'] for n in ['01', '02']], ['強化月間', '強化月間'])
        self.assertEqual(rows['adv_tower-001']['group_title'], '道')
        self.assertEqual(rows[sales]['category_id'], 'other.training_shared')
        self.assertEqual(rows[sales]['group_title'], 'NEXT IDOL AUDITION')
        self.assertEqual(rows[prefix + 'cmmn-00']['title'], '公式')
        self.assertEqual(rows[prefix + 'test-01']['character_ids'], ['test'])
        self.assertLess(rows[prefix + 'test-03']['order'], rows[prefix + 'test-01']['order'])
        self.assertLess(rows[prefix + 'cmmn-07']['order'], rows[prefix + 'cmmn-06']['order'])
        self.table('Story', [self.story('one', 'adv_sample'), self.story('official', high + '01')])
        official = next(e for e in self.build()['entries'] if e['script_id'] == high + '01')
        self.assertEqual((official['title'], official['category_id']), ('話', 'main.story'))

    def test_json_schema_contract(self):
        from jsonschema import Draft202012Validator
        schema = json.loads((Path(__file__).resolve().parents[1] / 'docs/story-index.schema.json').read_text())
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(self.build())

    def test_deterministic_and_five_roots(self):
        first = self.build()
        self.assertEqual(first, self.build())
        self.assertEqual({c['id'] for c in first['categories'] if c['parent_id'] is None},
                         {'main', 'character', 'support_card', 'event', 'other'})
        self.assertEqual(first['entries'][0]['category_id'], 'main.story')

    def test_shared_script_keeps_two_source_entries(self):
        self.table('ProduceStory', [{'id': 'alias', 'advAssetId': 'adv_sample', 'type': 'ProduceStoryType_Unknown'}])
        catalog = self.build()
        self.assertEqual(len(catalog['scripts']), 1)
        self.assertEqual(len(catalog['entries']), 2)
        alias = next(e for e in catalog['entries'] if e['id'].startswith('ProduceStory:'))
        self.assertEqual(alias['classification_basis'], 'shared_script')
        self.assertEqual(alias['category_id'], 'main.story')

    def test_birthday_alias_of_dearness_interlude(self):
        self.table('Character', [{'id': cid, 'firstName': cid, 'isPlayable': True}
                                 for cid in ('test', 'other')])
        self.table('Story', [
            self.story('interlude', 'adv_sample', type='StoryType_ExtraDearnessStory', characterId='test'),
            self.story('list-alias', 'adv_sample', type='StoryType_Birthday', characterId='test'),
            self.story('birthday', 'adv_birthday', type='StoryType_Birthday', characterId='test'),
            self.story('other-character', 'adv_sample', type='StoryType_Birthday', characterId='other'),
        ])
        entries = {e['source_record_id']: e for e in self.build()['entries']}
        alias = entries['Story:list-alias']
        self.assertEqual(alias['category_id'], 'character.dearness')
        self.assertEqual(alias['classification_basis'], 'shared_script')
        self.assertEqual(alias['source_type'], 'StoryType_Birthday')
        self.assertEqual(entries['Story:birthday']['category_id'], 'character.birthday')
        self.assertEqual(entries['Story:other-character']['category_id'], 'character.birthday')

    def test_unlisted_produce_story_is_not_lost(self):
        self.table('ProduceStory', [{'id': 'unlisted', 'advAssetId': 'adv_unlisted', 'type': 'ProduceStoryType_StepSchoolEvent'}])
        catalog = self.build()
        entry = next(e for e in catalog['entries'] if e['script_id'] == 'adv_unlisted')
        self.assertEqual(entry['category_id'], 'character.training_school')
        self.assertEqual(next(s for s in catalog['scripts'] if s['id'] == 'adv_unlisted')['text_status'], 'missing')

    def test_april_fool_enum_requires_explicit_event_evidence(self):
        cases = [
            ('story-other-01_hski-01', 'adv_startup_other-01_hski-01', 'event.campaign'),
            ('story-1st-anniversary-20250516', 'adv_startup_2025_anniv-01_cmmn-01', 'event.campaign'),
            ('story-aprilfool-20260402-01', 'adv_startup_2026_ef-01_cmmn-01', 'event.april_fool'),
            ('story-group-member', 'adv_group_member', 'event.april_fool'),
            ('story-thumbnail', 'adv_thumbnail', 'event.april_fool'),
        ]
        rows = [self.story(sid, asset, type='StoryType_AprilFool') for sid, asset, _ in cases]
        rows[-1]['thumbnailAssetId'] = 'img_general_event_aprilfool_test-story-banner'
        self.table('Story', rows)
        self.table('StoryGroup', [{
            'id': 'shared-source-type', 'title': 'イベント', 'storyType': 'StoryType_AprilFool',
            'storyIds': ['story-group-member'], 'headerAssetId': 'img_general_event_aprilfool_test-story-header',
        }])
        for _, asset, _ in cases:
            self.csv(asset)
        self.csv('adv_startup_other-99_test-01')
        catalog = self.build()
        entries = {e['script_id']: e for e in catalog['entries']}
        scripts = {s['id']: s for s in catalog['scripts']}
        for _, asset, category in cases:
            self.assertEqual(entries[asset]['category_id'], category)
            self.assertEqual(entries[asset]['source_type'], 'StoryType_AprilFool')
            self.assertEqual(scripts[asset]['metadata_status'], 'referenced')
        self.assertEqual(scripts['adv_startup_other-99_test-01']['metadata_status'], 'unlinked_masterdata')

    def test_download_extension_and_background_exclusion(self):
        self.table('AssetDownload', [{'id': 'adv_sample.txt'}, {'id': 'adv_tutorial_only.txt'}])
        self.table('PhotoBackground', [{'id': 'photo', 'backgroundAssetId': 'adv_room'}])
        catalog = self.build()
        self.assertEqual({s['id'] for s in catalog['scripts']}, {'adv_sample', 'adv_tutorial_only'})

    def test_prologue_dearness_uses_master_event_not_filename(self):
        asset = 'adv_dear_test_000-01-horizontal'
        self.table('Story', [self.story('introduction-01', asset,
            type='StoryType_PrologueDearnessStory', characterId='test')])
        self.table('StoryGroup', [{'id': 'introduction', 'title': 'エピソード0',
            'storyType': 'StoryType_PrologueDearnessStory', 'characterId': 'test',
            'storyIds': ['introduction-01'], 'headerAssetId': 'img_event-introduction-header'}])
        self.table('StoryEvent', [{'id': 'event-introduction', 'title': '紹介イベント',
            'storyEventType': 'StoryEventType_CharacterIntroduction', 'storyGroupId': 'introduction'}])
        self.csv(asset)
        catalog = self.build()
        entry = next(e for e in catalog['entries'] if e['script_id'] == asset)
        self.assertEqual(entry['category_id'], 'event.story')
        self.assertEqual(entry['classification_basis'], 'source_type')
        self.assertIn('StoryEvent:event-introduction', entry['group_ids'])
        group = next(g for g in catalog['groups'] if g['id'] == 'StoryGroup:introduction')
        self.assertEqual(group['parent_id'], 'StoryEvent:event-introduction')
        self.assertFalse(any(d['code'] == 'unmapped_script_source' for d in catalog['diagnostics']))

    def test_refine_adv_uses_type_as_stable_key(self):
        rows = [{'type': 'RefineAdvType_' + phase, 'title': phase, 'assetId': 'adv_event_refine_' + asset}
                for phase, asset in [('Opening', 'op-01'), ('Success', 'end-normal-01'),
                                     ('Failure', 'end-failure-01')]]
        for row in rows:
            self.csv(row['assetId'])
        self.table('RefineAdv', rows)
        catalog = self.build()
        entries = {e['source_type']: e for e in catalog['entries']}
        for row in rows:
            entry = entries[row['type']]
            self.assertEqual(entry['script_id'], row['assetId'])
            self.assertEqual(entry['category_id'], 'event.story')
        self.assertEqual(catalog['diagnostics'], [])
        rows[0]['title'] = 'Updated title'
        self.table('RefineAdv', rows)
        updated = next(e for e in self.build()['entries'] if e['source_type'] == rows[0]['type'])
        self.assertEqual(updated['id'], entries[rows[0]['type']]['id'])

    def test_refine_uses_help_title_and_only_known_supplementary_scripts(self):
        from index.web_assets import image_requests, display_ratio
        from jsonschema import Draft202012Validator
        self.table('HelpCategory', [{'id': 'help-refine', 'name': 'TOPS～初星プロデューサー等級試験～'}])
        self.table('FeatureLock', [{'tutorialType': 'TutorialType_Refine', 'viewConditionSetId': 'tops-open'}])
        self.table('ConditionSet', [{'id': 'tops-open', 'conditionType': 'ConditionType_TimeTerm',
                                     'beforeTime': 1797300000000}])
        phases = [('Failure', 'end-failure-01'), ('Success', 'end-normal-01'), ('Opening', 'op-01')]
        prefix = 'adv_event_refine_'
        self.table('RefineAdv', [{'type': 'RefineAdvType_' + phase, 'title': phase, 'assetId': prefix + name}
                                 for phase, name in phases])
        names = ['introduction-01', 'op-01', *('lesson-choice-' + x for x in 'abcd'),
                 *('setup-' + x for x in 'abcd'), 'end-normal-01', 'end-failure-01']
        for name in names + ['setup-e', 'introduction-02']:
            self.csv(prefix + name)
        catalog = self.build()
        schema = json.loads((Path(__file__).resolve().parents[1] / 'docs/story-index.schema.json').read_text())
        Draft202012Validator(schema).validate(catalog)
        group = next(g for g in catalog['groups'] if g['id'] == 'HelpCategory:help-refine')
        self.assertEqual(group['title'], 'TOPS～初星プロデューサー等級試験～')
        self.assertEqual(group['conditions']['visible_if'], 'tops-open')
        self.assertIn(group['image_asset_id'], image_requests(catalog))
        self.assertEqual(display_ratio(group['image_asset_id']), 3)
        rows = [e for e in catalog['entries'] if group['id'] in e['group_ids']]
        self.assertEqual([e['script_id'] for e in rows], [prefix + n for n in names])
        self.assertTrue(all(e['category_id'] == 'event.story' for e in rows))
        self.assertEqual([e['title'] for e in rows if e['title_source'] == 'source'],
                         ['Opening', 'Success', 'Failure'])
        self.assertEqual([rows[i]['title'] for i in [0, 2, 9]], ['TOPSとは', 'レッスン選択 A', 'セットアップ D'])
        self.assertEqual({s['id'] for s in catalog['scripts'] if s['metadata_status'] == 'unlinked_masterdata'},
                         {prefix + 'setup-e', prefix + 'introduction-02'})
        self.table('Story', [self.story('story-1', 'adv_sample'), self.story('explicit', prefix + 'setup-a')])
        explicit = next(e for e in self.build()['entries'] if e['script_id'] == prefix + 'setup-a')
        self.assertEqual(explicit['category_id'], 'main.story')
        self.assertNotIn(group['id'], explicit['group_ids'])

    def test_strict_failure_reports_unknown_type_without_replacing_output(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from index.__main__ import main
        self.table('Story', [self.story('unknown', 'adv_sample', type='StoryType_NewType')])
        output = self.root / 'catalog.json'
        output.write_text('previous catalog')
        log = StringIO()
        with patch('sys.argv', ['index', '--masterdata', str(self.master), '--stories',
                              str(self.stories), '--output', str(output), '--strict']), redirect_stderr(log):
            self.assertEqual(main(), 1)
        self.assertIn('StoryType_NewType', log.getvalue())
        self.assertIn('Story:unknown/advAssetId', log.getvalue())
        self.assertEqual(output.read_text(), 'previous catalog')

    def test_unlinked_masterdata_and_empty_status(self):
        self.csv('adv_orphan', [('info', 'adv_orphan.txt', '', ''), ('译者', '', '', '')])
        catalog = self.build()
        script = next(s for s in catalog['scripts'] if s['id'] == 'adv_orphan')
        self.assertEqual(script['metadata_status'], 'unlinked_masterdata')
        self.assertEqual(script['text_status'], 'empty')
        self.assertTrue(script['entry_ids'])

    def test_duplicate_csv_basename_fails(self):
        self.csv('adv_sample', folder='duplicate')
        with self.assertRaisesRegex(ValueError, 'Duplicate CSV'):
            self.build()

    def test_duplicate_primary_key_fails(self):
        self.table('Story', [self.story('same', 'adv_sample'), self.story('same', 'adv_different')])
        with self.assertRaisesRegex(ValueError, 'Duplicate source key'):
            self.build()

    def test_composite_key_keeps_character_variants(self):
        rows = [{'id': 'family', 'characterId': c, 'produceStoryId': 'p'} for c in ['test', 'second']]
        self.table('Character', [{'id': 'test'}, {'id': 'second'}])
        self.table('ProduceStory', [{'id': 'p', 'advAssetId': 'adv_sample', 'type': 'ProduceStoryType_Character'}])
        self.table('ProduceStoryGroup', rows)
        catalog = self.build()
        records = [r for r in catalog['source_records'] if r['table'] == 'ProduceStoryGroup']
        self.assertEqual(len(records), 2)
        entry = next(e for e in catalog['entries'] if e['id'].startswith('ProduceStory:'))
        self.assertEqual(entry['character_ids'], ['second', 'test'])

    def test_dynamic_context_keeps_voice_bindings_and_stable_identity(self):
        row = {'characterId': 'test', 'stepType': 'Lesson', 'number': 1,
               'advId': 'adv_lesson', 'voiceAssetId1': 'voice_1', 'voiceAssetId2': 'voice_2'}
        self.table('ProduceStepOpenLessonMotion', [row])
        first = next(e for e in self.build()['entries'] if e['script_id'] == 'adv_lesson')
        row.update(title='changed title', voiceAssetId1='voice_new')
        self.table('ProduceStepOpenLessonMotion', [row])
        second = next(e for e in self.build()['entries'] if e['script_id'] == 'adv_lesson')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(len(first['voice_bindings']), 2)
        self.assertNotEqual(first['voice_bindings'], second['voice_bindings'])

    def test_translation_edit_does_not_change_source_text_hash(self):
        first = self.build()['scripts'][0]
        self.csv('adv_sample', [('1', '試験', '原文', '译文')])
        second = self.build()['scripts'][0]
        self.assertEqual(first['source_text_sha256'], second['source_text_sha256'])
        self.assertNotEqual(first['file_sha256'], second['file_sha256'])
        self.assertEqual(second['translated_row_count'], 1)

    def test_membership_preserves_list_order_and_card_context(self):
        self.table('ProduceStory', [{'id': key, 'advAssetId': 'adv_' + key, 'type': 'ProduceStoryType_IdolCard', 'order': order}
                                    for key, order in [('a', 10), ('b', 1)]])
        self.table('IdolCard', [{'id': 'card', 'characterId': 'test', 'name': '卡', 'produceStoryIds': ['b', 'a']}])
        catalog = self.build()
        memberships = [m for m in catalog['memberships'] if m['group_id'] == 'IdolCard:card']
        self.assertEqual([m['entry_id'] for m in memberships], ['ProduceStory:b/advAssetId', 'ProduceStory:a/advAssetId'])
        entry = next(e for e in catalog['entries'] if e['id'] == 'ProduceStory:a/advAssetId')
        self.assertEqual(entry['idol_card_ids'], ['IdolCard:card'])
        self.assertEqual(entry['character_ids'], ['test'])

    def test_conditions_and_main_subset_hierarchy(self):
        self.table('Story', [self.story('story-1', 'adv_sample', viewConditionSetId='cd', unlockConditionSetId='cd')])
        self.table('ConditionSet', [{'id': 'cd', 'number': 1}, {'id': 'cd', 'number': 2}])
        self.table('MainStoryPart', [{'id': 'part'}])
        self.table('MainStoryChapter', [{'id': 'chapter', 'mainStoryPartId': 'part', 'mainStoryGroupId': 'whole'}])
        self.table('StoryGroup', [{'id': x, 'storyType': 'StoryType_Main', 'storyIds': ['story-1']} for x in ['whole', 'subset']])
        catalog = self.build()
        self.assertEqual(len(catalog['condition_sets']['cd']), 2)
        self.assertEqual(catalog['entries'][0]['conditions'], {'visible_if': 'cd', 'unlocked_if': 'cd'})
        group = next(g for g in catalog['groups'] if g['id'] == 'StoryGroup:subset')
        self.assertEqual(group['parent_id'], 'MainStoryChapter:chapter')
        self.assertEqual(group['parent_basis'], 'story_id_subset')

    def test_unknown_table_is_kept_and_flagged(self):
        self.table('FutureStory', [{'id': 'new', 'advAssetId': 'adv_future'}])
        catalog = self.build()
        self.assertIn('adv_future', {s['id'] for s in catalog['scripts']})
        self.assertTrue(any(d['code'] == 'unmapped_script_source' for d in catalog['diagnostics']))

    def test_dangling_reference_reported(self):
        self.table('StoryGroup', [{'id': 'group', 'storyIds': ['absent']}])
        self.assertTrue(any(d['code'] == 'dangling_story_reference' for d in self.build()['diagnostics']))

    def test_empty_story_asset_fails_instead_of_omission(self):
        self.table('Story', [self.story('empty', '')])
        with self.assertRaisesRegex(ValueError, 'missing or invalid script'):
            self.build()

    def test_snapshot_change_is_detected(self):
        snapshot = Snapshot(self.master)
        snapshot.read('Story.yaml')
        self.table('Story', [])
        with self.assertRaisesRegex(ValueError, 'Input changed'):
            snapshot.verify()

    def test_atomic_write_failure_preserves_previous_file(self):
        output = self.root / 'index.json'
        atomic_write(output, {'old': True})
        with patch('index.io.os.replace', side_effect=OSError('test')):
            with self.assertRaises(OSError):
                atomic_write(output, {'new': True})
        self.assertEqual(json.loads(output.read_text()), {'old': True})
        self.assertEqual(list(self.root.glob('.index.json*')), [])

    def test_group_cycle_rejected(self):
        catalog = self.build()
        catalog['groups'][0]['parent_id'] = catalog['groups'][0]['id']
        with self.assertRaisesRegex(ValueError, 'ancestry'):
            validate_catalog(catalog)


if __name__ == '__main__':
    unittest.main()


class EventBranchTests(unittest.TestCase):
    def test_explicit_choices_propagate_modes_and_terminate_cycles(self):
        builder=CatalogBuilder.__new__(CatalogBuilder)
        category='character.training_activity'
        def entry(name,modes):return {'id':name,'category_id':category,'produce_mode_ids':modes}
        builder.entries={'ProduceStory:a/advAssetId':entry('a',['first','nia']), 'ProduceStory:b/advAssetId':entry('b',[]), 'ProduceStory:c/advAssetId':entry('c',[])}
        tables={'ProduceStepEventDetail':[{'id':'a','produceStoryId':'a','produceStepEventSuggestionIds':['choice-a']},{'id':'b','produceStoryId':'b','produceStepEventSuggestionIds':['choice-b']}],
                'ProduceStepEventSuggestion':[{'id':'choice-a','successStepId':'b'},{'id':'choice-b','failStepId':'a'}]}
        builder.rows=lambda name:tables[name]
        builder.register=lambda table,row:table+':'+row['id']
        calls=[]
        def membership(child,gid,source,field):
            child['produce_mode_ids'].append(gid);calls.append((child['id'],source,field))
        builder.membership=membership
        builder.link_event_branches()
        self.assertEqual(builder.entries['ProduceStory:b/advAssetId']['produce_mode_ids'],['first','nia'])
        self.assertEqual(builder.entries['ProduceStory:c/advAssetId']['produce_mode_ids'],[])
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0][2],'successStepId')


class SharedTrainingTests(unittest.TestCase):
    def test_partial_roster_shared_script_moves_but_personal_and_cards_stay(self):
        builder=CatalogBuilder.__new__(CatalogBuilder)
        def entry(cat,chars):return {'category_id':cat,'character_ids':chars,'context':{},'classification_basis':'source_type'}
        school=[entry('character.training_school',['a']),entry('character.training_school',['b'])]
        personal=[entry('character.training_story',['a'])]
        card=[entry('character.idol_card',['a','b'])]
        unit=[entry('character.training_stage',['a','b'])]
        builder.by_script={'shared':school,'unique':personal,'card':card,'unit':unit}
        builder.classify_shared_training()
        self.assertEqual({e['category_id'] for e in school},{'other.training_shared'})
        self.assertEqual(school[0]['context']['shared_character_ids'],['a','b'])
        self.assertEqual(school[0]['context']['original_category_id'],'character.training_school')
        self.assertEqual(personal[0]['category_id'],'character.training_story')
        self.assertEqual(card[0]['category_id'],'character.idol_card')
        self.assertEqual(unit[0]['category_id'],'other.training_shared')


class HifOpeningTests(unittest.TestCase):
    def test_hif_character_openings_are_main_training_stories(self):
        builder=CatalogBuilder.__new__(CatalogBuilder)
        row={'produceType':'ProduceType_HatsuboshiIdolFestival','type':'ProduceAdvType_Opening','targetCharacterId':'hski'}
        self.assertEqual(builder.classify('ProduceSplitAdv',row),'character.training_story')
        self.assertEqual(builder.classify('ProduceSplitAdv',{**row,'targetCharacterId':''}),'other.training_shared')
        self.assertEqual(builder.classify('ProduceSplitAdv',{**row,'type':'ProduceAdvType_Ending'}),'character.training_stage')
        self.assertEqual(builder.classify('ProduceSplitAdv',{**row,'produceType':'ProduceType_First'}),'character.training_stage')
