"""Managed Inspector T22–T26. Real local API, temporary database and offline model replies."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from browser_batch import Server, Fixture, Store, Engine, ROOT, flatten, job, read_json, batch
from test_automatic import Responses, FIRST, SECOND, digest


class FourOutcomes(Responses):
    """A verified repair, one dispute with two objections, a repeated failure and a clean item."""
    def call(self, role, prompt, data):
        answer, receipt = super().call(role, prompt, data)
        if role == 'author' and isinstance(data, dict) and data['group'] in (3, 4):
            name = {3: '给窗台的花浇水', 4: '去车站接人'}[data['group']]
            answer['draft'] = json.loads(json.dumps(answer['draft'], ensure_ascii=False).replace('去西门取件', name))
        if role == 'review':
            for item, row in zip(data, answer['items']):
                if item['key'] in (SECOND, 'Session-003/T01'):
                    row['issues'].append(dict(category='defect', severity='P1', field='reply',
                        reason='回复未交代未查全时应继续核实', example='只依据第一页修改',
                        fix='补充未查全时不能修改的要求', decision='repair'))
        receipt['output'] = digest(answer)
        return answer, receipt


@contextmanager
def server(store):
    local = Server(0, quality=store)
    Thread(target=local.serve_forever, daemon=True).start()
    try:
        yield local
    finally:
        local.shutdown()
        local.server_close()


def click(page, action):
    page.locator(f'[data-spot="{action}"][data-id=""]').click()


def report(page, selector='[data-spot="report"][data-id=""]'):
    with page.expect_download() as download:
        page.locator(selector).click()
    return json.loads(download.value.path().read_text(encoding='utf8'))


def saved(page):
    page.locator('#spSave').filter(has_text='已保存到本机').wait_for()


def test_resume(out=None, channel='msedge'):
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        store = Store(tmp, 'resume')
        browser = pw.chromium.launch(channel=channel)
        errors = []

        def opened(k, sample=False, width=1440):
            page = browser.new_page(viewport=dict(width=width, height=1024))
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.set_default_timeout(8000)
            page.goto(f'{srv.origin}/?job={k}' + ('&tab=sample' if sample else ''))
            page.locator('#quality h1').wait_for()
            return page

        def capture(page, name):
            assert page.evaluate('document.body.scrollWidth <= innerWidth + 1')
            if out:
                page.screenshot(path=str(out / (name+'.png')), full_page=True)

        def auto(title, model, n=1):
            k = job(store, title, model, request='提醒管理', mode='create', turns=n,
                    purpose='production', limit=1, auto_apply=True)['id']
            return Engine(store, model).run(k)

        # The high tier item requires both a same-session turn and two source sessions.
        d = read_json(ROOT/'assets/example.json')
        d['cases'][4]['turns'][1]['sources'].append('Session-004/T01')
        d['cases'][3]['turns'][0]['sources'] = ['Session-001/T01']
        p = Fixture()
        k = job(store, '跨会话抽检', p, d, mode='audit')['id']
        initial = Engine(store, p).run(k)
        calls = len(p.calls)
        with server(store) as srv:
            desk = opened(k, True)
            desk.locator('#spAdvanced > summary').click()
            desk.locator('[data-filter="tier"]').select_option(label='高')
            desk.locator('[data-setting="scope"]').select_option(value='sessions')
            click(desk, 'draw')
            desk.locator('#spNote').fill('核对前文时发现遗漏')
            click(desk, 'issue')
            click(desk, 'next')
            desk.locator('#spNote').fill('还没判断的备注')
            saved(desk)
            original = report(desk)
            assert original['inclusionCounts'] == dict(target=1, session=1, source=3), original
            assert original['summary']['issue'] == 1 and original['summary']['todo'] == 4
            desk.reload()
            assert desk.locator('#spNote').input_value() == '还没判断的备注'
            assert original == report(desk)
            desk.close()
            again = opened(k, True)
            assert original == report(again)
            again.close()

        store = Store(tmp, 'resume')
        with server(store) as srv:
            a = opened(k, True, 390)
            assert original == report(a)
            assert a.locator('#spNote').input_value() == '还没判断的备注'
            capture(a, 'T22-重启恢复')
            assert store.get(k) == initial and len(p.calls) == calls
            print('T22 PASS · 5 轮样本、2 类补入、标记、未决备注及当前位置经刷新、重开、服务与数据库重连保持一致，未调用模型。')
            with patch.object(store, 'save_sample', side_effect=OSError('受控磁盘错误')):
                a.locator('#spNote').fill('保存失败后允许重试')
                a.locator('#spSave').filter(has_text='受控磁盘错误').wait_for()
                assert report(a)['rows'][1]['note'] == '保存失败后允许重试'
                capture(a, 'T23-保存失败')
            click(a, 'retry')
            saved(a)
            a.reload()
            assert a.locator('#spNote').input_value() == '保存失败后允许重试'
            a.close()

            model = Responses(repeats=0)
            state = auto('抽检反馈', model)
            item = state['id']
            a = opened(item, True)
            click(a, 'draw')
            a.locator('#spNote').fill('原稿漏写同名时要追问哪一条提醒。')
            a.locator('[data-spot="filter"][data-id="todo"]').click()
            click(a, 'flag')
            assert a.locator('#qaWhy').input_value()=='原稿漏写同名时要追问哪一条提醒。'
            assert store.get(item)==state
            assert '尚未提交反馈 1 轮' in a.locator('.spResult').inner_text()
            saved(a)
            amended='同名提醒有多条时，还需说明先问用户选择目标。'
            a.locator('#qaWhy').fill(amended)
            a.once('dialog', lambda d: d.accept())
            a.keyboard.press('Escape')
            assert a.locator('#spNote').input_value()=='原稿漏写同名时要追问哪一条提醒。'
            click(a, 'flag')
            assert a.locator('#qaWhy').input_value()==amended
            a.once('dialog', lambda d: d.accept())
            a.locator('#modal .qaDraft button').click()
            assert a.locator('#qaWhy').input_value()=='原稿漏写同名时要追问哪一条提醒。'
            b = opened(item, True)
            b.locator('#spNote').fill('新核对结果要求多条时明确追问目标。')
            saved(b)
            a.locator('[data-qa="confirm-flag"]').click()
            a.locator('#modal .inline-error').filter(has_text='其他窗口').wait_for()
            assert store.get(item) == state
            a.locator('#modal').get_by_text('取消', exact=True).click()
            a.locator('#spNote').fill('旧窗口仍要保留的个人备注')
            a.locator('#spSave').filter(has_text='其他窗口').wait_for()
            assert '旧窗口' in report(a)['rows'][0]['note']
            capture(a, 'T23-并发保护')
            a.once('dialog', lambda d:d.accept())
            click(a, 'reload')
            a.locator('#spSave').filter(has_text='已从本机恢复').wait_for()
            assert '新核对结果' in a.locator('#spNote').input_value()
            a.close()
            b.locator('#qaJob').select_option(value=k)
            b.locator('#quality h1').filter(has_text='跨会话抽检').wait_for()
            b.locator('#nav [data-id="sample"]').click()
            assert report(b)['job'] == k
            assert '新核对结果' not in b.locator('#spNote').input_value()
            b.close()
            b = opened(item, True)
            assert '新核对结果' in b.locator('#spNote').input_value()
            print('T23 PASS · 写入失败可见并可重试，旧窗口反馈和草稿均被拒，冲突副本可下载，跨批次隔离。')
            with patch('dual.Native', return_value=model):
                srv.native = True
                click(b, 'flag')
                b.locator('[data-qa="confirm-flag"]').click()
                b.locator('.bxName').get_by_text('已通过复检', exact=True).wait_for(timeout=22000)
                srv.native = False
            current = store.get(item)
            assert current['status']=='passed' and model.applied == 1
            assert current['revisions'][-1]['keys']==[FIRST]
            assert '新核对结果' in current['revisions'][-1]['reasons'][0]['reason']
            assert b.locator('.qaMetric-manualDone strong').inner_text()=='1'
            assert b.locator('.qaMetric-autoPass strong').inner_text()=='0'
            b.locator('#nav [data-id="sample"]').click()
            b.reload()
            b.locator('#spotPage summary').filter(has_text='历史抽检').click()
            assert '新核对结果' in report(b,'[data-spot="archive"]')['rows'][0]['note']
            assert not b.locator('#spNote').count()
            b.close()

            store = srv.quality = Store(tmp, 'outcomes')
            mixed = auto('四种质检结果', FourOutcomes(conflict=True), 4)
            c = opened(mixed['id'])
            assert len(mixed['issues']) >= 3
            counts = c.locator('.qaMetric strong').all_inner_texts()
            assert counts == ['4','1','1','1','1'], (counts,mixed['issues'])
            assert c.locator('.qaEntry button').first.get_attribute('data-id') in (SECOND,'Session-003/T01')
            assert c.locator('[data-qa="download"][data-id="work"]:enabled').count() == 0
            capture(c, 'T24-四类去重')
            for status in ('ruling','autoFail','first','autoPass'):
                c.locator('.qaMetric-'+status).click()
                assert c.locator('.qaEntry').count()==1
            c.close()
            print('T24 PASS · 4 道题按首次通过、修正通过、待裁决、修正失败各计 1 道，多条意见不重复，人工反馈题单列。')

            p = Fixture()
            key = job(store, '手改及旧建议', p, batch())['id']
            assert Engine(store, p).run(key)['status'] == 'preview'
            old = opened(key)
            old.locator('[data-qa="single"]').click()
            edit = opened(key)
            edit.locator('[data-qa="edit"]').click()
            reply = edit.locator('#qaReply').input_value()+'多条先澄清目标。'
            edit.locator('#qaReply').fill(reply)
            edit.locator('#qaWhy').fill('原回复未说明查询到多条提醒时需先追问。')
            edit.locator('[data-qa="confirm-edit"]').click()
            edit.get_by_text('等待运行', exact=True).wait_for()
            old.locator('[data-qa="confirm-apply"]').click()
            old.locator('#modal .inline-error').filter(has_text='刷新').wait_for()
            assert flatten(store.get(key)['doc'])[FIRST]['reply']==reply
            old.close()
            edit.close()

            store = srv.quality = Store(tmp, 'undo')
            p = Responses()
            state = auto('撤销自动修正', p)
            key = state['id']
            c = opened(key)
            c.locator('.qaTrail > summary').filter(has_text='独立复检通过').click()
            assert '回复遗漏多条时的追问' in c.locator('.qaTrail').inner_text()
            assert '完整原稿' in c.locator('.qaTrail').inner_text()
            assert '累计自动修正 1 次' in c.locator('.qaTrail').inner_text()
            assert c.locator('.qaTrail .qaDelta').count()
            capture(c,'T25-修正记录')
            c.locator('#nav [data-id="history"]').click()
            c.on('dialog',lambda d:d.accept('需要重新核对同名提醒时用户的授权范围。') if d.type=='prompt' else d.accept())
            p.repeats = 8
            c.locator('[data-qa="undo"]').click()
            c.get_by_text('等待运行',exact=True).wait_for()
            assert not store.get(key)['learned']
            reverted = Engine(store, p).run(key)
            assert reverted['status'] in ('reviewed','waiting') and reverted['issues'] and p.applied==1
            assert flatten(reverted['doc']) == flatten(reverted['source'])
            c.locator('[data-qa="refresh"]').click()
            c.locator('.qaTrail > summary').filter(has_text='已撤销').wait_for()
            c.close()
            print('T25 PASS · 旧预览不能覆盖手改，原稿、依据、差异、复检结论可查看，撤销后重验并保留争议，未再次自动应用。')

            p = Fixture(dispute=True)
            key = job(store, '裁决', p, read_json(ROOT/'assets/reminder-draft.json'))['id']
            disputed = Engine(store, p).run(key)
            c = opened(key)
            c.on('dialog',lambda d:d.accept())
            c.locator('.judgeOther > summary').click()
            c.locator('[data-id="supply"]').click()
            c.locator('#toast').filter(has_text='请先填写依据').wait_for(state='attached')
            assert store.get(key)==disputed
            c.locator('#qaReason').fill('本题只允许在完整查到一条同名提醒时改期，授权限于本轮。')
            c.locator('[data-id="supply"]').click()
            c.get_by_text('等待运行', exact=True).wait_for()
            assert Engine(store,p).run(key)['status']=='passed'
            c.close()
            print('T26 PASS · 正式反馈自动退回原题并复检，争议拒空、有效依据复检后通过。')
        browser.close()
        assert not errors, errors


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--out', type=Path)
    cli.add_argument('--channel', default='msedge')
    args = cli.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    test_resume(args.out, args.channel)
