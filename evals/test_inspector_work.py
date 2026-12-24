"""工作副本与真实离线预检的集成测试。不会连接评测服务。"""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from dataset_io import HEAD, PUBLIC_HEAD, public_row, make_grid  # noqa: E402
from inspector_work import Work, example  # noqa: E402
from review_state import affected, blockers, signature  # noqa: E402


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8')


def sheet(doc):
    return encode([HEAD, *[row for _, row in make_grid(doc)]])


def incoming(**files):
    return {'action': 'return', 'files': [
        {'name': name, 'base64': b64encode(content).decode('ascii')} for name, content in files.items()
    ]}


def unpack(raw):
    with ZipFile(BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def issues(snap, code):
    return [i for i in snap['report']['issues'] if i['code'] == code]


class InspectorWork(unittest.TestCase):
    def setUp(self):
        self.work = Work()
        self.good = example(False)

    def test_default_gold_matches_the_full_source_grid(self):
        from review_state import digest
        snap = self.work.snapshot()
        self.assertTrue(snap['gold'] and snap['demo'] and snap['canEdit'])
        self.assertFalse(snap['ready'] or snap['canPreflight'] or snap['lessonCandidates'])
        self.assertEqual(len(snap['rows']), 500)
        self.assertEqual(snap['report']['coverage']['sessions'], 104)
        archived = [(r['row'],r['values']) for r in snap['doc']['legacy_archive']['source_rows']]
        self.assertEqual(digest(archived), '0f0a420b54f98d77e2f4a7506b11556b87cbaada5958cbb34feaa597af55bf54')
        self.assertEqual([public_row(r) for _,r in snap['rows']], [public_row(r) for _,r in make_grid(snap['doc'])])
        self.assertEqual([r.source_cells for _,r in snap['rows']], [r for _,r in archived])
        self.assertEqual(snap['report']['coverage']['scenes']['个性化记忆'],100)
        self.assertEqual(sum(snap['report']['coverage']['tasks'].values()),500)
        with self.assertRaisesRegex(ValueError, '演示'):
            self.work.attachment({'action':'formal'})
        with self.assertRaises(ValueError):
            self.work.change({'action':'demo-fix','ci':0,'ti':0})

    def test_gold_baseline_is_bound_to_the_unmodified_preset(self):
        from unittest.mock import patch
        from inspector_work import gold_grid
        snap = self.work.snapshot()
        stats = snap['report']['coverage']
        self.assertEqual(stats['tool_source'], 'gold_baseline')
        self.assertEqual(stats['normal_calls'], {'0':234,'1':133,'2':92,'3':41})
        self.assertEqual((stats['tool_turns'],stats['zero_tool_turns']), (266,14))
        self.assertEqual((stats['web_combo_turns'],stats['web_combo_ordered']), (18,8))
        self.assertEqual(len(stats['tools']),19)
        self.assertEqual(sum(v['requests'] for v in stats['tools'].values()),440)
        self.assertEqual(stats['normal_requests'],440)
        self.assertEqual(stats['tools']['get_reminders'],dict(turns=22,requests=23))
        self.assertEqual(stats['tools']['web_search'],dict(turns=21,requests=21))
        self.assertEqual(stats['tools']['cancel_reminder'],dict(turns=18,requests=23))
        self.assertFalse(issues(snap,'DIM-01') or issues(snap,'POINT-01'))
        self.assertEqual([i['row'] for i in issues(snap,'POINT-11')],[70,71,79,222])
        self.assertEqual(len(issues(snap,'MIG-01')),386)
        self.assertGreaterEqual(snap['report']['affected_turns'],100)
        self.assertEqual(snap['blocked'],len(blockers(snap['report']['issues'])))
        self.assertTrue(issues(snap,'SCOPE-03'))
        self.assertEqual(json.loads(self.work.attachment({'action':'report'})[1])['coverage'],stats)
        self.assertIn('440 次预期请求',self.work.attachment({'action':'markdown'})[1].decode())
        with patch('inspector_work.read_json',return_value={'paths':{}}):
            self.assertIsNone(self.work.snapshot()['report']['coverage']['tools'])
        self.apply(self.turn(reply='这是一条本地修改后的回复。'))
        self.assertIsNone(self.work.snapshot()['report']['coverage']['tools'])
        self.assertEqual(self.work.change({'action':'undo'})['report']['coverage'],stats)
        self.work.load({'another.json':gold_grid()})
        self.assertIsNone(self.work.snapshot()['report']['coverage']['tools'])

    def test_gold_download_and_practice_copy_keep_distinct_contracts(self):
        from unittest.mock import patch
        from inspector_work import GOLD_SHA256
        name,raw=self.work.attachment({'action':'gold'})
        self.assertEqual(sha256(raw).hexdigest(),GOLD_SHA256)
        with patch('inspector_work.GOLD_SHEET') as file:
            file.read_bytes.return_value=b'wrong'
            with self.assertRaisesRegex(ValueError,'不一致'):
                self.work.attachment({'action':'gold'})
        file,work=self.work.attachment({'action':'work'})
        for upload in ({file:work},{name:raw}):
            self.work.load(upload)
            snap=self.work.snapshot()
            self.assertTrue(snap['qualityPending'])
            self.assertFalse(snap['mismatch'] or snap['canEdit'] or snap['ready'])
            self.assertEqual(len(issues(snap,'POINT-11')),4)
            self.assertFalse(issues(snap,'SCN-01') or issues(snap,'POINT-01'))
            self.assertIsNone(snap['report']['coverage']['tools'])

    def test_gold_original_and_reload_do_not_inherit_working_edits(self):
        original = self.work.snapshot()
        self.apply(self.turn(reply='仅用于本地工作副本的验证回复。'))
        self.assertNotEqual(self.work.snapshot()['rows'], original['rows'])
        name, raw = self.work.attachment({'action':'gold'})
        self.assertEqual(raw, (ROOT/'assets'/name).read_bytes())
        restored = Work()
        self.assertEqual(restored.snapshot()['rows'], original['rows'])
        restored.load({name:raw})
        self.assertTrue(restored.quality_pending)
        self.assertFalse(restored.snapshot()['canEdit'])
        self.assertFalse(self.work.snapshot()['lessonCandidates'])
        self.work.load_demo()
        again = self.work.snapshot()
        self.assertEqual(again['rows'], original['rows'])
        self.assertFalse(again['history'] or again['undo'] or again['redo'])
        self.assertGreater(again['version'], original['version'])
        self.load()
        self.assertFalse(self.work.snapshot()['gold'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action':'gold'})

    def test_practice_edits_keep_source_layout_through_undo_and_reimport(self):
        original = self.work.snapshot()
        ci, ti, row = 70, 4, 355  # historical memory task at Session-071/T05
        old = original['rows'][row][1]
        self.assertEqual((old[0],old[4]),('Session-071','T05'))
        reply = old[6].rstrip('。')+'！'
        edit = self.turn(ci,ti,reply=reply)
        preview = self.work.change(edit)
        self.assertEqual(preview['counts'],original['report']['counts'])
        saved = self.work.change(dict(edit,commit=True,stamp=preview['stamp']))
        self.assertEqual(self.work.change({'action':'undo'})['rows'],original['rows'])
        restored = self.work.change({'action':'redo'})
        copies = []
        for mode in ('draft','work'):
            name,blob = self.work.attachment({'action':mode})
            other = Work()
            other.load({name:blob})
            snap = other.snapshot()
            self.assertFalse(snap['canEdit'] or snap['mismatch'] or snap['ready'])
            copies.append(snap)
        for snap in (saved,restored,*copies):
            self.assertEqual(snap['rowFormats'],['gold']*500)
            new = snap['rows'][row][1]
            self.assertEqual((new[6],new.source_cells[6],new[8]),(reply,reply,''))
            self.assertEqual(new.source_cells[7:],old.source_cells[7:])
            self.assertEqual(snap['doc']['legacy_archive'],original['doc']['legacy_archive'])
            self.assertEqual([i['code'] for i in snap['report']['issues'] if i['row']==357],['MIG-01'])
            self.assertEqual(snap['report']['counts'],original['report']['counts'])

    def test_practice_punctuation_and_added_criteria_are_checked_separately(self):
        edit = deepcopy(self.work.doc)
        for case in edit['cases']:
            for turn in case['turns']:
                turn['reply'] += '！'
        edit['cases'][0]['task_goal'] = '仅补充本会话'
        edit['batch']['schema'] = 'v3'
        rows,report = self.work.assess(state=(edit,False))
        self.assertEqual([i['code'] for i in report['issues'] if i['level']=='error'],['POINT-11']*4)
        self.assertEqual(sum(i['code']=='MIG-01' for i in report['issues']),386)
        self.assertTrue(all(r.source_format=='gold' and r[6].endswith('！') for _,r in rows))
        turn = edit['cases'][70]['turns'][4]
        turn['points']['context_memory'][0].update(yes='新条件',no='仅补了一项负向条件')
        turn['context'] = '无效范围'
        rows,report = self.work.assess(state=(edit,False))
        self.assertIn('新条件',rows[355][1].source_cells[8])
        self.assertIn('仅补了一项负向条件',rows[355][1][8])
        found = {i['code'] for i in report['issues'] if i['row']==357}
        self.assertTrue({'MIG-01','MEM-01','POINT-01'} <= found)
        # A fully supplied draft is checked under the strict rules.
        full = deepcopy(self.good)
        full['legacy_archive'] = edit['legacy_archive']
        full['cases'][0]['turns'][0]['points']['reply'][0]['no']=''
        rows,report = self.work.assess(state=(full,False))
        self.assertEqual(rows[0][1].source_format,'draft')
        self.assertTrue(any(i['code']=='POINT-01' for i in report['issues']))

    def test_demo_never_publishes_even_after_valid_local_preflight(self):
        self.work.load({'demo.json':encode(self.good)},demo=True)
        self.work.receipt = dict(checked=signature(self.work.doc))
        self.assertFalse(self.work.snapshot()['ready'])
        with self.assertRaisesRegex(ValueError,'演示'):
            self.work.attachment({'action':'formal'})
        for mode in ('draft','work'):
            file,content=self.work.attachment({'action':mode})
            restored=Work()
            restored.load({file:content})
            self.assertTrue(restored.quality_pending)
            self.assertFalse(restored.snapshot()['ready'])

    def test_detached_demo_sheet_is_still_read_only(self):
        self.work.load({'demo.json':encode(self.good)},demo=True)
        name, raw=self.work.attachment({'action':'work'})
        sheet=unpack(raw)['dataset.xlsx']
        restored=Work()
        for files in ({'copied.xlsx':sheet}, {'draft.json':encode(self.good),'copied.xlsx':sheet}):
            restored.load(files)
            snap=restored.snapshot()
            self.assertEqual(snap['doc']['quality_pending']['kind'],'local_demo')
            self.assertFalse(snap['canEdit'] or snap['canPreflight'] or snap['ready'])
            with self.assertRaisesRegex(ValueError,'只读'):
                restored.change(dict(action='preflight'))

    def test_demo_order_cannot_be_opened_as_a_production_draft(self):
        name, raw = self.work.attachment({'action':'handoff'})
        restored = Work()
        restored.load({name:raw})
        self.assertTrue(restored.quality_pending)
        self.assertFalse(restored.snapshot()['canEdit'])
        self.load()
        with self.assertRaisesRegex(ValueError, '演示'):
            self.work.change(incoming(**{name:raw}))

    def test_turn_edit_rejects_ambiguous_indices_before_preview(self):
        self.load()
        for field in ('ci', 'ti'):
            for value in (-1, True, 0.0, '0', 500):
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError,'有效'):
                    self.work.change(dict(self.turn(), **{field:value}))
        self.assertEqual(self.work.doc, self.good)

    def load(self, doc=None):
        self.work.load({'draft.json': encode(self.good if doc is None else doc)})

    def turn(self, ci=0, ti=0, **updates):
        value = deepcopy(self.work.doc['cases'][ci]['turns'][ti])
        value.update(updates)
        return dict(action='turn', ci=ci, ti=ti, value=value)

    def apply(self, payload):
        preview = self.work.change(deepcopy(payload))
        self.assertTrue(preview['preview'])
        return self.work.change({**deepcopy(payload), 'stamp': preview['stamp'], 'commit': True})

    def test_bad_import_leaves_open_work_intact_and_archived_report_is_readonly(self):
        old = self.work.snapshot()
        with self.assertRaises(ValueError):
            self.work.load({'bad.json': b'{"cases":[], "cases":[]}'})
        self.assertEqual(self.work.snapshot(), old)
        self.work.load({'report.json': encode(old['report'])})
        snap = self.work.snapshot()
        self.assertEqual(snap['kind'], 'report')
        self.assertEqual(snap['report']['coverage']['turns'], len(old['rows']))
        self.assertEqual(snap['report']['counts'], old['report']['counts'])
        self.assertFalse(snap['canEdit'] or snap['canPreflight'] or snap['ready'])
        self.assertIsNone(snap['doc'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})

    def test_point_review_preserves_extract_and_still_requires_missing_rules(self):
        self.good['cases'][0]['turns'][0]['points']['reply'][0]['no'] = '回答错误。'
        self.work.load({'grid.json': sheet(self.good)})
        snap = self.work.snapshot()
        self.assertTrue(snap['canEdit'])
        self.assertEqual(make_grid(snap['doc']), make_grid(self.good))
        warning, = issues(snap, 'POINT-06')
        self.assertEqual(warning['level'], 'review')
        reviewed = self.work.change(dict(action='review', id=warning['id'], reason='已逐条比对原判据。'))
        self.assertEqual(issues(reviewed, 'POINT-06')[0]['level'], 'info')
        self.assertEqual(issues(reviewed, 'SCOPE-03')[0]['level'], 'pending')
        self.assertFalse(reviewed['canPreflight'])
        grid = json.loads(sheet(self.good))
        grid[1][7] = '无编号'
        self.work.load({'grid.json': encode(grid)})
        damaged = self.work.snapshot()
        self.assertIsNone(damaged['doc'])
        self.assertFalse(damaged['canEdit'])
        self.assertEqual(issues(damaged, 'POINT-01')[0]['level'], 'error')

    def test_preview_is_readonly_and_undo_redo_branching(self):
        self.load()
        origin = deepcopy(self.work.snapshot())
        payload = self.turn(reply='还可以借两本。', review='同义回答保留了两本的剩余额度。')
        preview = self.work.change(payload)
        self.assertEqual(preview['changed'], ['Session-001/T01'])
        self.assertEqual(preview['linked'], [])
        self.assertIn([['cases', 0, 'turns', 0, 'reply'], '还能借两本。', '还可以借两本。'], preview['diff'])
        self.assertEqual(self.work.snapshot(), origin)
        changed = self.work.change({**payload, 'commit': True, 'stamp': preview['stamp']})
        self.assertGreater(changed['version'], origin['version'])
        self.assertEqual(self.work.original, origin['doc'])
        self.assertEqual(changed['source'], origin['source'])
        self.assertTrue(changed['undo'])
        self.assertFalse(changed['redo'])
        undo = self.work.change({'action': 'undo'})
        self.assertEqual(undo['doc'], origin['doc'])
        self.assertTrue(undo['redo'])
        redo = self.work.change({'action': 'redo'})
        self.assertEqual(redo['doc'], changed['doc'])
        self.assertEqual(len(redo['history']), 3)
        self.work.change({'action': 'undo'})
        branched = self.apply(self.turn(reply='两本。', review='直接答出剩余两本即可。'))
        self.assertFalse(branched['redo'])
        with self.assertRaises(ValueError):
            self.work.change({'action': 'redo'})

    def test_original_review_requires_confirmation_when_turn_changes(self):
        self.load()
        previous = self.good['cases'][0]['turns'][0]['review']
        payload = self.turn(text='我最多能借五本书，已经借走三本。我还能借几本，只说数量，别再查了。')
        edited = self.apply(payload)
        self.assertFalse(edited['doc']['cases'][0]['turns'][0].get('review'))
        pending, = issues(edited, 'REVIEW-01')
        self.assertEqual(pending['level'], 'pending')
        self.assertFalse(edited['canPreflight'])
        self.work.change({'action': 'undo'})
        confirmed = self.apply({**payload, 'confirmed': True})
        self.assertEqual(confirmed['doc']['cases'][0]['turns'][0]['review'], previous)
        self.assertTrue(confirmed['canPreflight'])
        self.assertFalse(confirmed['ready'])

    def test_stale_same_turn_preview_cannot_overwrite_newer_edit(self):
        self.load()
        old = self.turn(reply='两本。', review='两本即可。')
        preview = self.work.change(old)
        newer = self.apply(self.turn(reply='还可再借两本。', review='只答还能借的数量。'))
        with self.assertRaises(ValueError):
            self.work.change({**old, 'commit': True, 'stamp': preview['stamp']})
        self.assertEqual(self.work.snapshot(), newer)

    def test_both_resolution_paths_preserve_original_conflict_for_undo(self):
        revised = deepcopy(self.good)
        revised['cases'][1]['turns'][0]['reply'] = '太好了，找到借书证就放心了。'
        self.work.load({'draft.json': encode(self.good), 'grid.json': sheet(revised)})
        conflict = self.work.snapshot()
        self.assertTrue(conflict['mismatch'])
        self.assertEqual(conflict['canonical'], make_grid(self.good))
        self.assertEqual(conflict['rows'], make_grid(revised))
        self.assertEqual(issues(conflict, 'SYNC-02')[0]['field'], 'G')
        self.assertFalse(conflict['canEdit'] or conflict['canPreflight'])
        with self.assertRaises(ValueError):
            self.work.change(self.turn(reply='不能直接覆盖。'))
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'work'})
        aligned = self.apply({'action': 'use-draft'})
        self.assertFalse(aligned['mismatch'])
        self.assertEqual(aligned['rows'], make_grid(self.good))
        undo = self.work.change({'action': 'undo'})
        self.assertTrue(undo['mismatch'])
        self.assertEqual(undo['rows'], conflict['rows'])
        merged = self.apply({'action': 'use-sheet'})
        self.assertFalse(merged['mismatch'])
        self.assertEqual(merged['rows'], make_grid(revised))
        self.assertFalse(merged['doc']['cases'][1]['turns'][0].get('review'))
        self.assertTrue(issues(merged, 'REVIEW-01'))
        self.assertTrue(issues(merged, 'LINK-01'))
        self.assertEqual(self.work.original, self.good)

    def test_blocking_errors_and_pending_evidence_cannot_be_waived(self):
        # This check needs known faults, not the current user-facing preset.
        self.work.load({'demo.json': encode(example())}, demo=True)
        snap = self.work.snapshot()
        self.assertTrue({'error', 'pending', 'review'} <= {i['level'] for i in blockers(snap['report']['issues'])})
        self.assertFalse(snap['canPreflight'])
        for item in snap['report']['issues']:
            if item['level'] in ('error', 'pending'):
                with self.subTest(item['code']), self.assertRaises(ValueError):
                    self.work.change(dict(action='review', id=item['id'], reason='已检查。'))
        with self.assertRaises(ValueError):
            self.work.change({'action': 'preflight'})
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})
        self.assertEqual(self.work.snapshot()['version'], snap['version'])

    def test_review_expires_along_memory_and_session_history(self):
        self.load()
        source = self.turn(1, text='我找到借书证了，以后就放在玄关的蓝盒子里，陪我高兴一下吧。',
                           review='分享找到证件的喜悦，允许简短祝贺。')
        preview = self.work.change(source)
        self.assertEqual(preview['linked'], ['Session-006/T01', 'Session-006/T02'])
        after = self.apply(source)
        notices = issues(after, 'LINK-01')
        self.assertEqual(len(notices), 2)
        self.assertFalse(after['canPreflight'])
        prior = signature(after['doc'])
        with self.assertRaises(ValueError):
            self.work.change(dict(action='review', id=notices[0]['id'], reason=' '))
        reason = '复查了来源和两次提问，固定位置与临时例外都未改变。'
        for item in notices:
            reviewed = self.work.change(dict(action='review', id=item['id'], reason=reason))
        self.assertTrue(reviewed['canPreflight'])
        self.assertEqual(signature(reviewed['doc']), prior)
        self.assertTrue(all(i['reviewed'] and i['decision'] == reason for i in issues(reviewed, 'LINK-01')))
        reloaded = Work()
        name, raw = self.work.attachment({'action': 'work'})
        reloaded.load({name: raw})
        self.assertTrue(reloaded.snapshot()['canPreflight'])
        changed = self.apply(self.turn(1, text='我总算找到借书证了，以后放在玄关蓝盒里，陪我高兴一下吧。',
                                       review='位置仍然是玄关蓝盒，接受等义表达。'))
        fresh = issues(changed, 'LINK-01')
        self.assertEqual([i['level'] for i in fresh], ['review', 'review'])
        self.assertFalse({i['id'] for i in fresh} & {i['id'] for i in notices})
        with self.assertRaises(ValueError):
            self.work.change(dict(action='review', id=notices[0]['id'], reason=reason))
        self.assertFalse(changed['canPreflight'])

    def test_removed_dependency_does_not_hide_downstream_changes(self):
        before = deepcopy(self.good)
        after = deepcopy(before)
        after['cases'][1]['turns'][0]['text'] += '这是固定位置。'
        after['cases'][5]['turns'][0]['sources'] = []
        changed, linked = affected(before, after)
        self.assertEqual(changed, {'Session-002/T01', 'Session-006/T01'})
        self.assertEqual(linked, {'Session-006/T02'})

    def test_return_rejects_scope_changes_and_conflicting_grid(self):
        self.good['batch']['protect'] = ['Session-001/T01']
        self.load()
        invalid = deepcopy(self.good)
        invalid['cases'][0]['turns'][0]['reply'] = '改写保护轮。'
        bad_layout = deepcopy(self.good)
        bad_layout['cases'][2]['sample_id'] = 'Session-099'
        bad_quota = deepcopy(self.good)
        bad_quota['batch'].pop('quotas')
        original = deepcopy(self.work.snapshot())
        for doc in (invalid, bad_layout, bad_quota):
            with self.assertRaises(ValueError):
                self.work.change(incoming(**{'draft.json': encode(doc)}))
        with self.assertRaises(ValueError):
            self.work.change(incoming(**{'draft.json': encode(self.good), 'grid.json': sheet(invalid)}))
        self.assertEqual(self.work.snapshot(), original)

    def test_backend_failure_location_and_repair_preview(self):
        invalid = deepcopy(self.good)
        invalid['cases'][3]['turns'][1]['rules'] = {'unknown': True}
        self.load(invalid)
        self.assertTrue(self.work.snapshot()['canPreflight'])
        bad = self.work.change({'action': 'preflight'})
        item, = issues(bad, 'PLATFORM-01')
        self.assertIn('unknown', item['reason'])
        self.assertEqual((item['session'], item['turn'], item['row']), ('Session-004', 'T02', 6))
        self.assertIsNone(bad['receipt'])
        self.assertFalse(bad['ready'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})
        proposal = self.turn(3, 1, review='核对设备查询和时间查询，不使用额外规则。')
        proposal['value'].pop('rules')
        preview = self.work.change(proposal)
        self.assertEqual(preview['counts']['error'], 0)
        self.assertTrue(issues(self.work.snapshot(), 'PLATFORM-01'))
        committed = self.apply(proposal)
        self.assertEqual(preview['counts'], committed['report']['counts'])
        self.assertTrue(committed['canPreflight'])
        self.assertFalse(committed['ready'])

    def test_platform_preflight_gives_receipt_without_edit_or_release(self):
        self.work.load({'agent.json': (ROOT / 'evals/reminder.json').read_bytes()})
        snap = self.work.snapshot()
        self.assertTrue(snap['canPreflight'])
        self.assertFalse(snap['canEdit'])
        checked = self.work.change({'action': 'preflight'})
        self.assertEqual(checked['receipt']['turns'], 1)
        self.assertFalse(checked['ready'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})

    def test_handoff_return_preflight_and_export_current_version(self):
        invalid = deepcopy(self.good)
        invalid['cases'][3]['turns'][1]['difficulty'] = '高'
        self.load(invalid)
        _, handoff = self.work.attachment(dict(action='handoff', code='DIFF-03'))
        transfer = unpack(handoff)
        self.assertEqual(json.loads(transfer['draft.json']), invalid)
        selected, = json.loads(transfer['history/selected.json'])
        self.assertEqual((selected['code'], selected['turn']), ('DIFF-03', 'T02'))
        self.assertEqual(json.loads(transfer['history/source-grid.json']), [PUBLIC_HEAD, *[public_row(row) for _,row in make_grid(invalid)]])
        self.assertIn('Session-004/T02', transfer['修订单.md'].decode('utf-8'))
        repaired = json.loads(transfer['draft.json'])
        revised = repaired['cases'][3]['turns'][1]
        revised.update(difficulty='中', review='复查新音量与北京时间均需单独查询，两项可换序。')
        fresh = self.apply(incoming(**{'draft.json': encode(repaired)}))
        self.assertTrue(fresh['canPreflight'])
        self.assertFalse(fresh['ready'])
        self.assertIn('DIFF-03', fresh['history'][-1]['removed'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})
        first = self.work.change({'action': 'preflight'})
        self.assertTrue(first['ready'])
        _, original = self.work.attachment({'action': 'formal'})
        self.assertEqual(json.loads(unpack(original)['draft.json']), repaired)
        change = self.turn(text='我有张借阅证，一次能借五本，已经借了三本。只告诉我还能借几本，别再查了。',
                           review='本轮直接提供总额和已借本数，仍答两本即可。')
        edited = self.apply(change)
        self.assertFalse(edited['ready'])
        self.assertIsNone(edited['receipt'])
        with self.assertRaises(ValueError):
            self.work.attachment({'action': 'formal'})
        second = self.work.change({'action': 'preflight'})
        self.assertTrue(second['ready'])
        self.assertNotEqual(first['receipt']['checked'], second['receipt']['checked'])
        name, published = self.work.attachment({'action': 'formal'})
        pack = unpack(published)
        self.assertEqual(json.loads(pack['draft.json']), edited['doc'])
        manifest = json.loads(pack['manifest.json'])
        self.assertEqual((manifest['sessions'], manifest['rows']), (6, 8))
        for file, checksum in manifest['files'].items():
            self.assertEqual(sha256(pack[file]).hexdigest(), checksum)
        entry, = manifest['packages']
        payload = pack['platform/' + entry['file']]
        self.assertEqual(sha256(payload).hexdigest(), entry['sha256'])
        self.assertEqual(json.loads(payload)['cases'][0]['turns'][0]['text'], change['value']['text'])
        self.work.load({name: published})
        reopened = self.work.snapshot()
        self.assertEqual(reopened['kind'], 'paired')
        self.assertEqual(reopened['doc'], edited['doc'])
        self.assertFalse(reopened['ready'] or reopened['mismatch'])
        self.assertTrue(reopened['canPreflight'])


if __name__ == '__main__':
    unittest.main()
