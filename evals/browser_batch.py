"""Exercise the actual local batch API and inspector using deterministic offline replies."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

from test_dual import Fixture, ROOT
from dual import Engine, Store, flatten, job, read_json
from inspector import Server


def batch():
    draft = read_json(ROOT / 'assets/reminder-draft.json')
    template = json.dumps(draft['cases'][0], ensure_ascii=False)
    names = ('去西门取件', '去车站接人', '给窗台的花浇水', '下楼买牛奶')
    draft['cases'] = []
    for number, name in enumerate(names, 1):
        case = json.loads(template.replace('去西门取件', name))
        case['sample_id'] = f'Session-{number:03d}'
        turn = case['turns'][0]
        for group in turn['tool_score_groups']:
            group['source']['row'] = number + 1
        if number <= 2:
            turn['branches'][0]['predicate']['all'][1]['value'] = 2
        draft['cases'].append(case)
    draft['batch'].update(sessions=len(names), turns=len(names))
    return draft


def test_batch(out=None, repo=None, channel='msedge'):
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        store = Store(tmp, 'browser')
        provider = Fixture()
        k = job(store, '提醒管理 · 条件授权与查询复核', provider, batch())['id']
        engine = Engine(store, provider)
        state = engine.run(k)
        first, second = 'Session-001/T01', 'Session-002/T01'
        assert state['status'] == 'preview' and set(state['candidates']) == {first, second}
        other = job(store, '另一批任务', provider, batch(), purpose='demo')['id']
        service = Server(0, quality=store, **({'repo': repo} if repo else {}))
        Thread(target=service.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel=channel)
        errors = []

        def open_page(width):
            page = browser.new_page(viewport={'width': width, 'height': 1100})
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.set_default_timeout(11000)
            page.goto(f'{service.origin}/?job={k}')
            page.locator('#quality h1').filter(has_text='条件授权与查询复核').wait_for()
            return page

        def capture(page, name):
            assert page.evaluate('document.body.scrollWidth <= innerWidth + 1')
            if out:
                page.screenshot(path=str(out / (name + '.png')))

        try:
            desk, mobile = open_page(1480), open_page(390)
            for page, name in [(desk, 'preview'), (mobile, 'mobile')]:
                assert page.locator('.qaMetric-passed strong').inner_text() == '2'
                assert page.locator('.qaMetric-preview strong').inner_text() == '2'
                assert page.locator('[data-qa="download"][data-id="work"]').is_disabled()
                assert 'BR-08' in page.locator('.qaCall').first.inner_text()
                assert '条件分支' in page.locator('.qaProposal').inner_text()
                label = page.locator('.qaEntry button b').first.inner_text()
                for query in (label, label.replace(' ', '').replace('·', ''), first):
                    page.locator('#qaQuery').fill(query)
                    assert page.locator('#qaCount').inner_text() == '1 轮'
                    assert page.locator('.qaEntry button').get_attribute('data-id') == first
                page.locator('#qaQuery').fill('')
                page.locator('#nav [data-id="library"]').click()
                page.locator('#bookQuery').fill(label)
                assert page.locator('#bookTable tbody tr').count() == 1
                page.locator('#nav [data-id="issues"]').click()
                capture(page, name)
                page.locator('#nav [data-id="analysis"]').click()
                page.locator('.bxSubnav [data-qa="view"][data-id="insights"]').click()
                page.locator('[data-inspect="dictionary"]').click()
                assert page.locator('#inspectionBody .insCard').count() == 4
                page.locator('[data-inspect="atomic"]').click()
                assert page.locator('#inspectionBody table td').count() > 0
                page.locator('#nav [data-id="issues"]').click()
                page.locator('[data-qa="single"]').click()
                page.locator('#modal .qaProposal').wait_for()
                assert page.locator('#modal').evaluate('(d) => d.scrollWidth <= d.clientWidth + 1')
                page.locator('#modal').get_by_text('取消', exact=True).click()
                page.locator('[data-qa="count"][data-id="passed"]').click()
                assert page.locator('.qaEntry').count() == 2
                page.locator('#nav [data-id="sample"]').click()
                assert page.locator('#spAdvanced:not([open])').count()==1
                if out and name=='preview':
                    page.screenshot(path=str(out/'sampling.png'))
                page.locator('#spAdvanced > summary').click()
                page.locator('[data-filter="scene"]').select_option(label='行动与办事')
                page.locator('#spSize').fill('1')
                page.locator('[data-spot="draw"]').click()
                assert page.locator('.qaEntry').count() == 1
                key = page.locator('.qaEntry button').get_attribute('data-id')
                assert key in ('Session-003/T01', 'Session-004/T01')
                assert flatten(state['doc'])[key]['text'] in page.locator('#spDetail h2').inner_text()
                page.locator('#spNote').fill('需核对语义与工具限制')
                page.locator('[data-spot="issue"]').click()
                assert page.locator('[data-spot="filter"][data-id="issue"] b').inner_text()=='1'
                with page.expect_download() as download:
                    page.locator('[data-spot="report"]').click()
                report = json.loads(download.value.path().read_text(encoding='utf8'))
                assert report['summary']['issue']==1 and report['rows'][0]['key']==key
                capture(page, name + '-sample')
                page.locator('[data-spot="open"]').click()
                page.locator('.judgeEvidence > summary').click()
                page.get_by_text('可见上下文与会话目标', exact=True).click()
                assert flatten(state['doc'])[key]['text'] in page.locator('#qaDetail h2').inner_text()
                assert page.locator('.qaEntry').count() == 4
            assert state['version'] == store.get(k)['version']
            mobile.locator('[data-qa="all"]').click()
            desk.locator('#qaQuery').fill('去车站')
            desk.locator('#qaMarkAll').check()
            desk.locator('[data-qa="selected"]').click()
            assert desk.locator('#modal .qaProposal').count() == 1
            desk.locator('[data-qa="confirm-apply"]').click()
            desk.get_by_text('等待运行', exact=True).wait_for()
            after = flatten(store.get(k)['doc'])
            assert after[first] == state['candidates'][first]['before']
            assert after[second] == state['candidates'][second]['after']
            mobile.locator('[data-qa="confirm-apply"]').click()
            mobile.locator('#modal .inline-error').filter(has_text='刷新').wait_for()
            mobile.close()
            desk.locator('#qaQuery').fill('')
            assert engine.run(k)['status'] == 'preview'
            desk.locator('[data-qa="all"]').wait_for()
            assert desk.locator('.qaMetric-preview strong').inner_text() == '1'
            # All four user-visible views are unchanged. Hold the fresh open
            # review to verify progress, controls and reuse in the live launcher.
            release = Event()
            original = provider.call

            def paused(role, *args):
                assert role != 'blind', 'unchanged visible material was resubmitted'
                if role == 'review':
                    assert release.wait(20), 'live check was not released'
                return original(role, *args)

            with patch('dual.Native', return_value=provider) as native, patch.object(provider, 'call', paused):
                service.native = service.auto_run = True
                try:
                    desk.locator('[data-qa="refresh"]').click()
                    desk.locator('[data-qa="all"]').click()
                    desk.get_by_text('确认应用并复检', exact=True).click()
                    desk.locator('.qaProgress').filter(has_text='开卷核验').wait_for()
                    assert desk.locator('[data-qa="edit"]').count() == 0
                    assert desk.locator('[data-qa="download"][data-id="work"]').is_disabled()
                    native.assert_called_once()
                finally:
                    release.set()
                    service.native = service.auto_run = False
                desk.get_by_text('已通过复检', exact=True).wait_for()
            assert store.get(k)['reused']['blind'] == 4
            assert desk.locator('.qaMetric-passed strong').inner_text() == '4'
            capture(desk, 'passed')
            if repo:
                desk.locator('#nav [data-id="export"]').click()
                pack = desk.locator('.bxPack').filter(has_text='平台导入包')
                assert '可发起校验' in pack.inner_text() and '可下载' not in pack.inner_text()
                desk.locator('#nav [data-id="issues"]').click()
            for kind in ['work'] + (['formal'] if repo else []):
                with desk.expect_download(timeout=90000) as receipt:
                    desk.locator(f'[data-qa="download"][data-id="{kind}"]').click()
                with ZipFile(receipt.value.path()) as archive:
                    assert archive.namelist()
                    if kind == 'work':
                        assert set(archive.namelist())=={'dataset.xlsx','draft.json','质检摘要.html','manifest.json'}
                        assert not any(name.startswith('history/') for name in archive.namelist())
                        assert json.loads(archive.read('draft.json')) == store.get(k)['doc']
                    else:
                        assert archive.namelist()==['agent-001.json']
                        assert sum(len(c['turns']) for c in json.loads(archive.read('agent-001.json'))['cases'])==4
            # Another tab must be able to recover its review, including an unfinished note.
            watcher = open_page(390)
            watcher.locator('#nav [data-id="sample"]').click()
            watcher.locator('[data-spot="draw"]').click()
            watcher.locator('#spNote').fill('核对结果不完整时的条件')
            watcher.locator('[data-spot="issue"]').click()
            watcher.locator('[data-spot="next"]').click()
            watcher.locator('#spNote').fill('尚未标记的笔记')
            with watcher.expect_download() as original_download:
                watcher.locator('[data-spot="report"][data-id=""]').click()
            original_bytes = original_download.value.path().read_bytes()
            old = json.loads(original_bytes)
            desk.locator('[data-qa="edit"]').click()
            assert desk.locator('#qaText').is_editable() is False
            assert desk.locator('#qaSpeaker').is_disabled()
            reply = desk.locator('#qaReply')
            revised = '我核对过了。'+reply.input_value()
            reply.fill(revised)
            desk.once('dialog',lambda dialog:dialog.dismiss())
            desk.keyboard.press('Escape')
            assert desk.locator('#modal').is_visible()
            desk.once('dialog',lambda dialog:dialog.accept())
            desk.keyboard.press('Escape')
            desk.locator('[data-qa="edit"]').click()
            assert desk.locator('#qaReply').input_value()==revised
            assert desk.locator('#modal .qaDraft').is_visible()
            desk.locator('#qaWhy').fill('明确参考回复中的改期与复查动作，避免误解。')
            desk.locator('[data-qa="confirm-edit"]').click()
            desk.get_by_text('等待运行', exact=True).wait_for()
            assert desk.locator('[data-qa="download"][data-id="work"]').is_disabled()
            assert revised in [t['reply'] for t in flatten(store.get(k)['doc']).values()]
            watcher.bring_to_front()
            archived = watcher.locator(f'[data-spot="report"][data-id="{old["version"]}"]')
            archived.wait_for(timeout=18000)
            assert not watcher.locator('#spNote,[data-spot="flag"]').count()
            assert old['job'] == k and old['version'] < store.get(k)['version']
            assert any(row['note']=='尚未标记的笔记' for row in old['rows'])
            with watcher.expect_download() as recovered:
                archived.click()
            assert recovered.value.path().read_bytes() == original_bytes
            capture(watcher, 'old-sample')
            assert engine.run(k)['status'] == 'passed'
            watcher.locator('[data-qa="refresh"]').click()
            watcher.locator('[data-spot="draw"]').click()
            assert watcher.locator('#spNote').input_value() == ''
            assert watcher.locator('[data-spot="filter"][data-id="issue"] b').inner_text() == '0'
            assert archived.is_visible()
            watcher.locator('#qaJob').select_option(value=other)
            watcher.locator('#quality h1').filter(has_text='另一批任务').wait_for()
            watcher.locator('#nav [data-id="sample"]').click()
            assert not watcher.locator('[data-spot="report"]').count()
            watcher.close()
            desk.locator('[data-qa="refresh"]').click()
            desk.get_by_text('已通过复检', exact=True).wait_for()
            desk.locator('#nav [data-id="sample"]').click()
            # The watcher’s newly drawn sample survives the tab and batch switch.
            desk.locator('#spSave').filter(has_text='已从本机恢复').wait_for()
            desk.locator('[data-spot="configure"]').click()
            desk.locator('#spSize').fill('1')
            desk.locator('[data-spot="draw"]').click()
            key = desk.locator('.qaEntry button').get_attribute('data-id')
            reason='请补充提醒列表不完整时不能擅自改期的依据。'
            desk.locator('#spNote').fill(reason)
            desk.locator('[data-spot="issue"]').click()
            assert not store.get(k).get('flags')
            desk.locator('[data-spot="flag"]').click()
            desk.locator('#qaWhy').wait_for()
            assert desk.locator('#qaWhy').input_value()==reason
            desk.locator('[data-qa="confirm-flag"]').click()
            desk.get_by_text('待修订', exact=True).wait_for()
            assert desk.locator('[data-qa="download"][data-id="work"]').is_disabled()
            assert key in store.get(k)['flags']
            limited = read_json(ROOT / 'assets/reminder-draft.json')
            restricted = job(store, '仅可修改回复', provider, limited, columns='G')['id']
            assert engine.run(restricted)['status'] == 'passed'
            desk.goto(f'{service.origin}/?job={restricted}')
            desk.locator('[data-qa="edit"]').click()
            assert desk.locator('#qaReply').is_editable()
            assert desk.locator('#qaSpeaker').is_disabled()
            assert desk.locator('#qaDifficulty').is_disabled()
            assert desk.locator('#yes-reply0').is_editable() is False
            assert desk.locator('#advanced-branches').is_editable() is False
            rejected = job(store, '并行出题局部退回', provider, mode='create',
                           request='提醒管理', turns=4, limit=1)
            rejected.update(status='author_rejected', draft_group_ids=[2,4],
                            draft_groups=[limited,limited], failed_groups={'1':'材料不足','3':'参数错误'},
                            blind_groups_done=[4], group_blind={'4':{'proofs':{first:{}}}})
            store.save(rejected, '保留独立完成的分组')
            desk.goto(f"{service.origin}/?job={rejected['id']}")
            desk.get_by_text('已盲审轮次', exact=True).wait_for()
            assert '第 1、3 组未通过' in desk.locator('.bxPending').inner_text()
            assert desk.locator('.bxPending .bxFacts b').all_inner_texts() == ['4','2','2 / 4','1']
            desk.get_by_text('查看已保存原稿', exact=True).click()
            desk.locator('#bookTable').get_by_text('第 4 组 · '+first, exact=True).wait_for()
            assert not desk.locator('[data-qa="edit"],[data-qa="download"]').count()
            desk.locator('#bookTable [data-qa="open-row"]').last.click()
            desk.get_by_text(f'第 4 组 · {first}（临时编号 {second}）', exact=True).wait_for()
            assert not errors, errors
            # A partial checkout with both historical sentinel files cannot export.
            partial = Path(tmp) / 'incomplete-platform'
            for file in ['src/agentDatasetV3.js', 'config/agent-judge-binary.json']:
                path = partial / file
                path.parent.mkdir(parents=True)
                path.touch()
            (partial / 'local-service').mkdir()
            service.repo = partial
            for report_first in (True, False):
                trial = service.quality = Store(tmp, 'label-' + str(report_first))
                fixture = Fixture()
                item = job(trial, '首审标签', fixture, mode='create', request='出一道提醒管理题。',
                           turns=1, report_first=report_first)
                item = Engine(trial,fixture).run(item['id'])
                assert item['status']=='passed' and not item['cycle'] and not item['revisions'], item['status']
                desk.goto(f"{service.origin}/?job={item['id']}")
                desk.locator('.bxName').get_by_text('首审通过', exact=True).wait_for()
                desk.locator('#nav [data-id="export"]').click()
                assert desk.locator('[data-qa="download"][data-id="work"]').is_enabled()
                assert desk.locator('[data-qa="download"][data-id="formal"]').is_disabled()
                assert 'package.json' in desk.locator('.bxPack').filter(has_text='平台导入包').inner_text()
            assert not errors, errors
            print('OK: job link, preview, responsive layout, sampling, stale submission, '
                  'partial and full application, managed recheck, live progress, export, scope, editing, feedback, '
                  'displayed numbers, versioned sampling downloads, first review and missing platform files')
        finally:
            browser.close()
            service.shutdown()
            service.server_close()


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--out', type=Path)
    cli.add_argument('--repo', type=Path, help='Also test platform export with this local repository')
    cli.add_argument('--channel', default='msedge')
    args = cli.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    test_batch(args.out, args.repo, args.channel)
