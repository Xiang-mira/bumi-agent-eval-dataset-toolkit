"""Exercise the five live-batch views against an isolated server and scripted receipts."""
import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from test_dual import Engine, Fixture, Store, job
from test_review_queue import FirstGroup, FIRST
from inspector_work import example
from inspector import Server
from review_queue import mutate
import dual


def demo_batches(store):
    sample=example(False)
    p=Fixture()
    p.author,p.reviewer='演示模型 A','演示模型 B'
    audit=job(store,'布米综合能力评测 · 五场景样例',p,sample,mode='audit',purpose='demo')
    Engine(store,p).run(audit['id'])
    rejected=job(store,'布米综合能力评测 · 分组核验',p,mode='create',turns=16,limit=8,
                 request='覆盖五大场景，保留完整会话',purpose='demo',parts=[{'turns':8},{'turns':8}])
    error='Session-001/T03 工具第 2 项需明确对应工具名 get_robot_status'
    rejected.update(status='author_rejected',draft_groups=[deepcopy(sample)],blueprints=[{}],
                    error='首稿未通过，已停止重复出题。'+error,
                    author_returns=[dict(group=2,attempt=x,errors=[error]) for x in (1,2)])
    rejected['frozen']['protocol']='old-version'
    store.save(rejected,'模拟退回')
    # Never present incompatible environments as a single approved table.
    split=job(store,'分组环境不一致',p,mode='create',turns=24,limit=8,
              request='综合能力评测',purpose='demo',parts=[{'turns':8} for _ in range(3)])
    revised=deepcopy(sample)
    revised['batch']['identity']='another-demo-id'
    split.update(status='author_rejected',draft_groups=[sample,revised],blueprints=[{},{}],
                 error='批次环境不一致')
    store.save(split,'模拟分组前提冲突')
    first=FirstGroup()
    first.interrupted=True
    key=job(store,'首审报告下载与版本核验',first,mode='create',request='提醒管理',turns=2,limit=1)['id']
    state=Engine(store,first).run(key)
    assert state['status']=='reviewed'
    return audit['id'],rejected['id'],split['id'],key,first


def test_views(out,channel):
    with TemporaryDirectory() as tmp,sync_playwright() as pw:
        store=Store(tmp,'views')
        audit,rejected,split,key,first=demo_batches(store)
        errors=[]
        if out:
            out.mkdir(exist_ok=True,parents=True)
        with Server(0,quality=store) as service, patch.object(service,'start_job',side_effect=AssertionError('unexpected model call')) as run:
            Thread(target=service.serve_forever,daemon=True).start()
            browser=pw.chromium.launch(channel=channel)
            page=browser.new_page(viewport={'width':1440,'height':920})
            page.set_default_timeout(6500)
            page.on('pageerror',lambda err: errors.append(str(err)))
            def go(view):
                page.locator(f'#nav [data-id="{view}"]').click()
                assert page.locator('#nav [aria-current]').get_attribute('data-id')==view
            def select(s):
                page.locator('#qaJob').select_option(value=s)
                page.wait_for_function('id=>!waiting && qualityState.current.id===id',arg=s)
            def check(name=None):
                assert not errors,errors
                assert page.evaluate('document.body.scrollWidth<=innerWidth+1'),name
                if out and name:
                    page.screenshot(path=str(out/(name+'.png')))
            def button(action,id):
                return page.locator(f'[data-qa="{action}"][data-id="{id}"]').first
            try:
                page.goto(service.origin+'/?job='+audit)
                page.locator('#qaQuery').wait_for()
                assert page.locator('.qaEntry').count()==8
                # Navigating the guide must not discard a filter or the active turn.
                initial_text = page.locator('#qaDetail h2').inner_text()
                page.get_by_role('button', name='下一题', exact=True).click()
                assert page.locator('#qaDetail h2').inner_text()!=initial_text
                page.get_by_role('button', name='上一题', exact=True).click()
                assert page.locator('#qaDetail h2').inner_text()==initial_text
                page.locator('#qaQuery').fill('借书证')
                selected = page.locator('#qaDetail .qaOver').inner_text()
                if page.locator('#batchTools').is_visible():
                    page.locator('#batchTools summary').click()
                page.locator('#guideLink').click()
                assert not page.locator('#app').is_visible()
                assert page.locator('#guidePrev').is_disabled()
                check('guide')
                for i in range(9):
                    assert page.locator('#guidePage article:visible').count()==1
                    assert page.locator('#guidePage article').nth(i).is_visible()
                    assert page.locator('#guideMenu [aria-current="page"]').count()==1
                    assert page.url.endswith('#guide/'+page.locator('article:visible').get_attribute('id'))
                    page.locator('#guideNext').click()
                assert page.locator('#qaQuery').input_value()=='借书证'
                assert page.locator('#qaDetail .qaOver').inner_text()==selected
                if page.locator('#batchTools').is_visible():
                    page.locator('#batchTools summary').click()
                page.locator('#guideLink').click()
                page.locator('#guideMenu button').nth(4).click()
                page.keyboard.press('ArrowLeft')
                assert page.locator('#revise').is_visible()
                page.keyboard.press('ArrowRight')
                assert page.locator('#decide').is_visible()
                page.keyboard.press('Escape')
                assert page.locator('#app').is_visible()
                page.locator('#qaQuery').fill('')
                page.locator('#batchTools summary').click()
                switch=page.locator('#toolbar [data-a="nav:issues"]')
                assert switch.bounding_box()['x']>page.viewport_size['width']*.75
                go('library')
                page.locator('#bookQuery').fill('接人')
                assert not page.locator('#bookTable tbody tr').count()
                page.locator('#bookQuery').fill('借书证')
                assert page.locator('#bookTable tbody tr').count()>=1
                page.locator('[data-qa="clear-book"]').first.click()
                page.locator('[data-book="tier"]').select_option('高')
                assert page.locator('#bookTable tbody tr').count()==2
                page.locator('[data-qa="clear-book"]').first.click()
                check('library')
                go('analysis')
                assert page.locator('.bxDonut b').inner_text()=='8'
                check('coverage')
                page.locator('[data-by="scene"][data-id="行动与办事"]').click()
                assert page.locator('#bookTable tbody tr').count()==3
                page.locator('#bookTable button').first.click()
                assert page.locator('#bookRead strong').first.get_attribute('title')=='Session-004/T01'
                check('reading')
                page.locator('#bookRead').get_by_role('button',name='下一题').click()
                assert page.locator('#bookRead strong').first.get_attribute('title')!='Session-004/T01'
                page.locator('#bookRead').get_by_role('button',name='上一题').click()
                page.locator('#bookRead').get_by_role('button',name='进入核验').click()
                assert page.evaluate('qualityKey')=='Session-004/T01'
                go('analysis')
                button('analysis-mode','tools').click()
                assert 'get_robot_status' in page.locator('.bxDash').inner_text()
                page.locator('[data-by="tool"][data-id="get_robot_status"]').click()
                assert page.locator('#bookTable tbody tr').count()==2
                go('analysis')
                button('analysis-mode','feel').click()
                assert page.locator('.bxVoice').count()==5
                assert '不影响导出' in page.locator('#quality').inner_text()
                check('feel')
                for width in (1060,800,765,390,340):
                    page.set_viewport_size({'width':width,'height':880})
                    if page.locator('#batchTools').is_visible():
                        page.locator('#batchTools summary').click()
                    page.locator('#guideLink').click()
                    if width<=800:
                        page.locator('#guideSelect').select_option(value='6')
                        assert page.locator('#export').is_visible()
                    check()
                    page.locator('#guideReturn').click()
                    for view in ('issues','library','history','export','sample','analysis'):
                        go(view)
                        check()
                    for mode in ('tools','coverage'):
                        button('analysis-mode',mode).click()
                        check()
                page.set_viewport_size({'width':1440,'height':920})
                select(rejected)
                assert page.locator('.bxStopped').count()==1
                assert 'get_robot_status' in page.locator('.bxReturn').inner_text()
                assert not page.locator('.qaMetric').count() and not page.locator('[data-qa="resume"]').count()
                check('rejected')
                go('library')
                assert page.locator('#bookTable tbody tr').count()==8
                page.locator('#bookTable button').first.click()
                assert page.locator('#dialogTitle').inner_text()==f'第 1 组 · {FIRST}（临时编号 {FIRST}）'
                assert '内容只供核对' in page.locator('#modal').inner_text()
                assert not page.locator('#modal [data-qa="edit"]').count()
                page.keyboard.press('Escape')
                go('export')
                assert not button('download','initial').count()
                assert all(button('download',k).is_disabled() for k in ('work','formal'))
                select(split)
                go('library')
                assert page.locator('#savedGroup option').count()==2
                page.locator('#savedGroup').select_option('2')
                assert page.locator('#bookTable tbody tr').count()==8
                page.locator('#bookTable button').first.click()
                assert '第 2 组' in page.locator('#dialogTitle').inner_text()
                page.keyboard.press('Escape')
                go('analysis')
                assert page.locator('.bxDonut b').inner_text()=='8'
                assert page.locator('#savedGroup').input_value()=='2'
                go('export')
                assert not page.locator('[data-qa="download"]:enabled').count()
                select(key)
                version=store.get(key)['version']
                go('export')
                assert button('download','work').is_disabled() and button('download','formal').is_disabled()
                check('export')
                with page.expect_download() as event:
                    page.locator('#quality').get_by_text('其他导出选项',exact=True).click()
                    button('download','initial').click()
                archive=Path(tmp)/'initial.zip'
                event.value.save_as(archive)
                with ZipFile(archive) as z:
                    assert z.testzip() is None and 'report.md' in z.namelist()
                go('history')
                page.locator('#quality .bxSwitch [data-qa=history-mode][data-id=timeline]').click()
                assert page.locator('#qaPerformance').is_visible()
                page.locator('#quality .bxSwitch [data-qa=history-mode][data-id=rules]').click()
                assert '本项目经验' in page.locator('#quality').inner_text()
                page.locator('#batchTools summary').click()
                switch.click()
                if page.locator('#batchTools').is_visible():
                    page.locator('#batchTools summary').click()
                page.locator('#guideLink').click()
                page.locator('#guideMenu button').last.click()
                assert page.locator('#local').is_visible()
                page.locator('#guideReturn').click()
                page.locator('[data-a="load"]').first.click()
                page.locator('#files').set_input_files(archive)
                page.locator('[data-a="upload"]').click()
                page.locator('.hero').filter(has_text='首审原稿 · 只读').wait_for()
                page.locator('[data-a="downloads"]').click()
                for action in ('return','handoff','download:work'):
                    assert page.locator(f'#modal [data-a="{action}"]').is_disabled()
                page.keyboard.press('Escape')
                page.locator('[data-a="nav:quality"]').click()
                page.locator('#qaJob').wait_for()
                assert page.locator('#qaJob').input_value()==key
                assert store.get(key)['version']==version
                dual.request_revision(store,key,version,[FIRST])
                state=Engine(store,first).run(key)
                mutate(store,key,state['version'],'apply',keys=[FIRST])
                state=Engine(store,first).run(key)
                page.locator('[data-qa="refresh"]').click()
                page.wait_for_function('v=>qualityState.current.version===v',arg=state['version'])
                go('history')
                button('history-mode','changes').click()
                assert page.locator('.bxTurnLog').count()>0
                assert not page.locator('.bxEdit .qaDelta:visible').count()
                page.locator('.bxTurnLog').filter(has=page.locator('.qaDelta')).first.locator('summary').first.click()
                assert page.locator('.bxEdit .qaDelta:visible').count()>0
                go('export')
                assert button('download','work').is_enabled()
                with page.expect_download() as receipt:
                    page.locator('#quality').get_by_text('其他导出选项',exact=True).click()
                    button('download','initial').click()
                assert receipt.value.path().read_bytes()==archive.read_bytes()
                check()
                run.assert_not_called()
                print('OK: six views, partial/rejected states, coverage drill-down, read-only import, revision diff, frozen ZIP, responsive layouts')
            finally:
                browser.close()
                service.shutdown()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path)
    p.add_argument('--channel',default='msedge')
    args=p.parse_args()
    test_views(args.out,args.channel)
