"""Optional smoke test for the shared inspector views. Requires local Playwright."""
import argparse
import json
import sys
import threading
import time
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from inspector import Server


def main(channel, screenshot=None):
    with Server(0) as http, sync_playwright() as driver:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        browser = driver.chromium.launch(channel=channel, headless=True)
        page = browser.new_page(viewport={'width': 1376, 'height': 920}, accept_downloads=True)
        page.set_default_timeout(8000)
        faults = []
        page.on('pageerror', lambda exc: faults.append(str(exc)))
        page.on('dialog', lambda dlg: dlg.accept())

        def wait(condition):
            deadline = time.monotonic() + 12
            while not page.evaluate(condition):
                if time.monotonic() > deadline:
                    raise AssertionError((faults, page.locator('body').inner_text()[-500:]))
                page.wait_for_timeout(80)

        def click(key):
            page.locator(f'[data-a="{key}"]:visible').first.click()
            wait('!waiting && !!S')
            assert not faults, faults

        def switch(name):
            page.locator(f'[data-inspect="{name}"]').click()
            assert page.locator('#inspectionBody').inner_text() and not faults, faults

        try:
            page.goto(http.origin, wait_until='networkidle')
            wait('typeof S !== "undefined" && !!S && !waiting')
            click('nav:insights')
            switch('features')
            body = page.locator('#inspectionBody')
            assert '缺少正向考点' not in body.inner_text()
            body.locator('[data-feature-scope]').click()
            page.locator('#inspectionQuery').fill('get_robot_status')
            assert 'get_robot_status' in body.locator('table tr').nth(1).text_content()
            body.locator('table summary').first.click()
            assert 'get_robot_status' in body.inner_text()
            body.locator('[data-feature-scope]').click()
            assert page.locator('#inspectionQuery').input_value() == ''
            # Project batch-only fields into this isolated tab without saving or starting a job.
            switch('metrics')
            assert not body.locator('[data-qa="count"]').count()
            page.evaluate('''() => {
              const key='Session-001/T01';
              const j={id:'isolated',version:1,rows:{[key]:{}},exportable:false,
                insights:{metrics:{'阻断问题':0},coverage:{planned:1,designed:0,
                  gaps:['adjust_volume 缺少正向考点'],features:[
                    {id:'adjust_volume',name:'调整音量',required:true,status:'缺少正向考点',positive:0},
                    {id:'get_robot_status',name:'查询设备状态',required:false,status:'缺少正向考点',positive:0}]}},
                issues:[{key,code:'REQ-01',decision:'human'}]};
              inspection.render({j,r:{running:false}});
            }''')
            state = body.locator('.insStatus')
            assert '待处理 1 项 · 涉及 1 轮' in state.inner_text() and '静态阻断 0 项' in state.inner_text()
            assert '暂不可正式导出' in state.inner_text()
            assert state.locator('[data-qa="count"][data-id="issues"]').is_visible()
            switch('features')
            assert '调整音量 缺少正向考点' in body.inner_text() and '查询设备状态' not in body.inner_text()
            body.locator('[data-feature-scope]').click()
            assert '未纳入本批' in body.inner_text()
            page.evaluate('() => inspection.render()')
            click('load')
            page.locator('#files').set_input_files(ROOT / 'assets' / 'preload-example.json')
            click('upload')
            wait("!waiting && !document.querySelector('#modal').open && S.doc.cases[0].turns[0].speaker==='B'")
            click('nav:insights')
            for width in (1320, 390):
                page.set_viewport_size({'width': width, 'height': 910})
                for name in ['features', 'atomic', 'memory', 'preload', 'security', 'dictionary', 'metrics']:
                    switch(name)
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1'), (width, name)
            page.set_viewport_size({'width': 1320, 'height': 910})
            switch('preload')
            if screenshot:
                page.set_viewport_size({'width': 1480, 'height': 900})
                page.locator('#toast').wait_for(state='hidden')
                page.screenshot(path=str(screenshot))
                click('nav:data')
                click('row:0')
                page.set_viewport_size({'width':1480,'height':1060})
                page.screenshot(path=str(screenshot.with_name('inspector.png')))
                click('nav:insights')
                switch('preload')
            assert '环境导入待确认' in page.locator('#inspectionBody').inner_text()
            with page.expect_download() as event:
                click('download:preload')
            assert '本版本已生成交接包' in page.locator('#inspectionBody').inner_text()
            assert '环境导入待确认' in page.locator('#inspectionBody').inner_text()
            with ZipFile(event.value.path()) as zipped:
                assert set(zipped.namelist()) == {'memory_preload.json', '预置记忆.xlsx'}
                assert json.loads(zipped.read('memory_preload.json'))['memory_preload'][0]['owner'] == 'A'
            switch('dictionary')
            page.locator('#inspectionActor').select_option('B')
            assert page.locator('#inspectionBody .insCard').count() == 1
            page.locator('#inspectionBody summary').first.click()
            click('goto:Session-001/T01')
            page.locator('#person').select_option('B')
            assert page.locator('#picks .pick').count() == 1
            assert page.locator('[data-k="speaker"]').input_value() == 'B'
            click('nav:sample')
            if page.locator('#spAdvanced:not([open])').count():
                page.locator('#spAdvanced > summary').click()
            page.locator('[data-filter="speaker"]').select_option(label='A')
            page.locator('[data-setting="scope"]').select_option('sessions')
            page.locator('#spSize').fill('1')
            page.locator('[data-spot="draw"]').click()
            with page.expect_download() as event:
                page.locator('[data-spot="report"]').click()
            sample=json.loads(event.value.path().read_bytes())
            assert sample['settings']['count']==1 and len(sample['rows'])==11
            assert {r['speaker'] for r in sample['rows']}=={'A'}
            assert not faults, faults
            print('Seven inspector views, two viewport sizes, speaker filter and standalone preload passed')
        finally:
            browser.close()
            http.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--channel', default='msedge')
    parser.add_argument('--screenshot', type=Path)
    args=parser.parse_args()
    main(args.channel,args.screenshot)
