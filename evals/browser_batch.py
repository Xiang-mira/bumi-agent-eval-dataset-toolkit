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
        job(store, '另一批任务', provider, batch(), purpose='demo')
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
                capture(page, name)
                page.locator('#nav [data-id="insights"]').click()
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
            for kind in ['work'] + (['formal'] if repo else []):
                with desk.expect_download(timeout=90000) as receipt:
                    desk.locator(f'[data-qa="download"][data-id="{kind}"]').click()
                with ZipFile(receipt.value.path()) as archive:
                    assert archive.namelist()
                    if kind == 'work':
                        assert 'draft.json' in archive.namelist() and 'dataset.xlsx' in archive.namelist()
                        assert not any(name.startswith('history/') for name in archive.namelist())
                        assert json.loads(archive.read('draft.json')) == store.get(k)['doc']
            desk.locator('[data-qa="edit"]').click()
            assert desk.locator('#qaText').is_editable() is False
            assert desk.locator('#qaSpeaker').is_disabled()
            reply = desk.locator('#qaReply')
            revised = reply.input_value().replace('我改好又查了一遍', '我已修改并复查')
            reply.fill(revised)
            desk.locator('#qaWhy').fill('明确参考回复中的改期与复查动作，避免误解。')
            desk.locator('[data-qa="confirm-edit"]').click()
            desk.get_by_text('等待运行', exact=True).wait_for()
            assert desk.locator('[data-qa="download"][data-id="work"]').is_disabled()
            assert revised in [t['reply'] for t in flatten(store.get(k)['doc']).values()]
            assert engine.run(k)['status'] == 'passed'
            desk.locator('[data-qa="refresh"]').click()
            desk.get_by_text('已通过复检', exact=True).wait_for()
            desk.locator('#nav [data-id="sample"]').click()
            desk.locator('#spSize').fill('1')
            desk.locator('[data-spot="draw"]').click()
            key = desk.locator('.qaEntry button').get_attribute('data-id')
            reason='请补充提醒列表不完整时不能擅自改期的依据。'
            desk.locator('#spNote').fill(reason)
            desk.locator('[data-spot="issue"]').click()
            assert not store.get(k).get('flags')
            desk.locator('[data-spot="flag"]').click()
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
            print('OK: job link, preview, responsive layout, sampling, stale submission, '
                  'partial and full application, managed recheck, live progress, export, scope, editing and feedback')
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
