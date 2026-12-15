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


def test_browser(out):
    with tempfile.TemporaryDirectory() as root, sync_playwright() as pw:
        p=Fixture(dispute=True)
        st=Store(root,'demo')
        draft=read_json(ROOT/'assets/reminder-draft.json')
        k=job(st,'提醒管理 · 条件授权审核',p,draft,purpose='demo')['id']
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
                assert page.evaluate("document.body.scrollWidth<=innerWidth+1")
                assert page.locator('.qaCall').first.inner_text().find('P1')>=0
                if out:
                    page.screenshot(path=str(out/(name+'.png')),full_page=True)
                page.locator('#qaReason').fill('已确认只允许查询完整且唯一时修改，其他情况先澄清。')
            desk.locator('[data-id="isolate"]').click()
            desk.get_by_text('已隔离',exact=True).wait_for()
            mobile.locator('[data-id="supply"]').click()
            mobile.locator('#toast').filter(has_text='版本').wait_for(state='attached')
            assert st.get(k)['status']=='isolated'
            desk.locator('#qaReason').fill('上一条规定有效，本次已明确唯一匹配才修改。')
            desk.locator('[data-id="supply"]').click()
            desk.get_by_text('待原生任务',exact=True).wait_for()
            assert st.get(k)['status']=='pending'
            srv.shutdown();srv.server_close()
            srv=server()
            page=opened(1400)
            page.get_by_text('待原生任务',exact=True).wait_for()
            state=Engine(Store(root,'demo'),p).run(k)
            assert state['status']=='passed'
            page.locator('[data-qa="refresh"]').click()
            page.get_by_text('已通过复检',exact=True).wait_for()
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
