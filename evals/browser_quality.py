"""Browser acceptance of the durable adjudication view, using local fixtures only."""
from pathlib import Path
from threading import Thread
import argparse
import json
import sys
import tempfile

from playwright.sync_api import sync_playwright

from test_dual import Fixture,ROOT
from dual import job,Engine,Store,adjudicate,read_json,flatten
from inspector import Server


class AdjudicationSample(Fixture):
    def call(self,role,prompt,data):
        from review_state import digest
        obj,receipt=super().call(role,prompt,data)
        if role=='review':
            for row in obj['items']:
                for item in row['issues']:
                    item.update(field='branches',reason='需要确认一次查询是否能取得全部候选，才能判断唯一。',
                                example='若只返回第一页的一条记录，下一页可能还有同名提醒。',
                                fix='补充查询结果的完整性约定，未核实前不得修改。')
            receipt['output']=digest(obj)
        return obj,receipt


def test_browser(out):
    with tempfile.TemporaryDirectory() as root, sync_playwright() as pw:
        p=AdjudicationSample(dispute=True)
        st=Store(root,'demo')
        draft=read_json(ROOT/'assets/reminder-draft.json')
        k=job(st,'提醒管理 · 条件授权审核',p,draft,purpose='demo',request='核对提醒唯一匹配条件和复查证据。')['id']
        state=Engine(st,p).run(k)
        assert state['status']=='waiting'
        def server():
            service=Server(0,quality=st)
            Thread(target=service.serve_forever,daemon=True).start()
            return service
        srv=server()
        browser=pw.chromium.launch(channel='msedge')
        errors=[]
        try:
            def opened(w):
                page=browser.new_page(viewport={'width':w,'height':980})
                page.on('pageerror',lambda err:errors.append(str(err)))
                page.on('dialog',lambda d:d.accept())
                page.set_default_timeout(8000)
                page.goto(srv.origin)
                page.locator('[data-a="nav:quality"]').click()
                page.locator('#quality h1').wait_for()
                return page
            desk=opened(1480)
            mobile=opened(390)
            for page,name in [(desk,'desktop'),(mobile,'mobile')]:
                page.locator('#qaReason').wait_for()
                page.locator('.judgeEvidence > summary').click()
                page.get_by_text('原始建集要求与分组目标',exact=True).click()
                assert page.get_by_text('核对提醒唯一匹配条件和复查证据。',exact=False).first.is_visible()
                page.get_by_text('原始建集要求与分组目标',exact=True).click()
                page.get_by_text('逐条证据与重复归责检查',exact=True).click()
                assert page.get_by_text('检查本轮对应事实和指定限制。',exact=False).first.is_visible()
                page.get_by_text('逐条证据与重复归责检查',exact=True).click()
                page.locator('#qaFilter').select_option(label='业务争议')
                page.locator('.judgeEvidence > summary').click()
                page.get_by_text('工具契约、版本与权限',exact=True).click()
                assert page.get_by_text(draft['batch']['revision'],exact=False).first.is_visible()
                page.get_by_text('工具契约、版本与权限',exact=True).click()
                page.locator('summary').filter(has_text='原话要求与判据对应').click()
                assert page.get_by_text('按实际授权执行相应操作',exact=False).first.is_visible()
                page.locator('summary').filter(has_text='原话要求与判据对应').click()
                page.locator('#qaFilter').select_option(label='全部轮次')
                page.locator('#qaScene').select_option(label='行动与办事')
                page.locator('.judgeEvidence > summary').click()
                page.get_by_text('可见上下文与会话目标',exact=True).click()
                assert page.get_by_text('可见上下文与会话目标',exact=True).is_visible()
                page.get_by_text('可见上下文与会话目标',exact=True).click()
                assert page.evaluate("document.body.scrollWidth<=innerWidth+1")
                page.locator('.judgeEvidence > summary').click()
                assert 'P1' not in page.locator('#qaDetail').inner_text()
                assert '查询' in page.locator('.judgeIssue').first.inner_text()
                if out:
                    page.screenshot(path=str(out/(name+'.png')),full_page=True)
                page.locator('#qaReason').fill('已确认只允许查询完整且唯一时修改，其他情况先澄清。')
                if page.locator('#batchTools').is_visible():
                    page.locator('#batchTools summary').click()
                page.locator('#guideLink').click()
                page.locator('#guideNext').click()
                page.locator('#guidePrev').click()
                page.locator('#guideReturn').click()
                assert page.locator('#qaReason').input_value()=='已确认只允许查询完整且唯一时修改，其他情况先澄清。'
                page.reload()
                page.locator('#qaReason').wait_for()
                assert page.locator('#qaReason').input_value()=='已确认只允许查询完整且唯一时修改，其他情况先澄清。'
                page.locator('.judgeOther > summary').click()
            desk.locator('[data-id="isolate"]').click()
            desk.locator('.bxName').get_by_text('已隔离',exact=True).wait_for()
            mobile.locator('[data-id="supply"]').click()
            mobile.locator('#toast').filter(has_text='版本').wait_for(state='attached')
            assert st.get(k)['status']=='isolated'
            assert desk.locator('#qaReason').input_value()==''
            desk.locator('.judgeOther > summary').click()
            desk.locator('#qaReason').fill('工具约定本题成功查询返回完整列表。失败或缺失时不能据此修改。')
            desk.locator('[data-id="supply"]').click()
            desk.get_by_text('等待运行',exact=True).wait_for()
            assert st.get(k)['status']=='pending'
            srv.shutdown();srv.server_close()
            srv=server()
            page=opened(1400)
            page.get_by_text('等待运行',exact=True).wait_for()
            from test_binding_recovery import Fault
            from qa_contract import InvalidReference
            before=st.get(k)['decisions']
            try:
                Engine(st,Fault('blind','foreign',2)).run(k)
                raise AssertionError('accepted a foreign blind review')
            except InvalidReference:
                pass
            assert before and st.get(k)['decisions']==before
            srv.native=True
            page.locator('[data-qa="refresh"]').click()
            page.locator('.qaCall').filter(has_text='复检暂停。裁决已保存').wait_for()
            page.get_by_text('继续复检',exact=True).wait_for()
            assert '上次处理未完成' not in page.locator('#quality').inner_text()
            srv.native=False
            state=Engine(Store(root,'demo'),p).run(k)
            assert state['status']=='passed'
            page.locator('[data-qa="refresh"]').click()
            page.get_by_text('已通过复检',exact=True).wait_for()
            assert '复检暂停' not in page.locator('#quality').inner_text()
            assert not errors,errors
            print('OK: desktop, mobile, isolate, stale submission, resume after restart, review')
        finally:
            browser.close()
            srv.shutdown()
            srv.server_close()


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--out',type=Path)
    args=cli.parse_args()
    if args.out:
        args.out.mkdir(parents=True,exist_ok=True)
    test_browser(args.out)
