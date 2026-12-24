"""Exercise the sampling page against the inspector's local 500-row preset."""
import json
from threading import Thread

from playwright.sync_api import sync_playwright

from test_dual import ROOT  # Add the skill's scripts directory to sys.path.
from dataset_io import HEAD, PUBLIC_HEAD, make_grid, public_row
from inspector import Server


def run():
    with Server(0) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel='msedge')
        page = browser.new_page(viewport={'width': 1340, 'height': 880})
        faults, requests = [], []
        page.on('pageerror', lambda err: faults.append(str(err)))
        page.on('request', lambda req: requests.append(req.url) if req.method == 'POST' else None)
        page.set_default_timeout(12000)
        def click(action):
            page.locator(f'[data-spot="{action}"]').first.click()

        def select(field, value):
            page.locator(f'[data-setting="{field}"]').select_option(value=value)

        def check_layout():
            assert page.evaluate('document.body.scrollWidth <= innerWidth+1')

        try:
            page.goto(server.origin+'/?tab=sample')
            totals = page.locator('#spTotals b')
            assert totals.first.inner_text() == '500'
            page.locator('[data-a="nav:stats"]').click()
            coverage = page.locator('#toolCoverage')
            assert coverage.locator('tbody tr').count() == 19
            assert '440 次' in coverage.inner_text() and '266 轮' in coverage.inner_text()
            assert 'undefined' not in coverage.inner_text()
            assert coverage.locator('tr').filter(has_text='web_search').locator('td').all_inner_texts()[1:] == ['21','21']
            page.set_viewport_size({'width':390, 'height':840})
            check_layout()
            page.locator('[data-a="nav:sample"]').click()
            initial = len(requests)
            assert not page.locator('#spAdvanced').evaluate('el=>el.open')
            page.locator('#spAdvanced > summary').click()
            select('unit','percent')
            page.locator('#spSize').fill('12')
            assert totals.nth(1).inner_text() == '60'
            page.locator('.spPlanDetails > summary').click()
            select('mode','proportional')
            assert sum(map(int,page.locator('.spLine b').all_inner_texts())) == 60
            select('axis','tier')
            select('mode','custom')
            inputs = page.locator('[data-quota]')
            assert inputs.count() == 3
            for i,n in enumerate([0,1,2]):
                inputs.nth(i).fill(str(n))
            inputs.first.fill('9999')
            assert page.locator('[data-spot="draw"]').is_disabled()
            inputs.first.fill('0')
            assert totals.nth(1).inner_text() == '3'
            for width in (1060,800,390,340):
                page.set_viewport_size({'width':width,'height':860})
                check_layout()
            click('draw')
            check_layout()
            assert page.locator('#spotPage .qaEntry').count()==3
            click('issue')
            assert page.locator('[data-id="issue"] b').inner_text()=='0'
            page.locator('#spNote').fill('复核示例 <b>原文</b>')
            click('issue')
            click('next')
            click('ok')
            assert page.locator('[data-id="todo"] b').inner_text()=='1'
            click('ok')
            assert page.locator('[data-id="todo"] b').inner_text()=='0'
            page.locator('[data-spot="filter"][data-id="issue"]').click()
            assert page.locator('#spotPage .qaEntry').count()==1
            assert page.locator('[data-spot="flag"]').count()==0
            page.locator('#guideLink').click()
            page.locator('#guideSelect').select_option(label='8　抽检与记录问题')
            page.locator('#guideReturn').click()
            assert page.locator('#spNote').input_value()=='复核示例 <b>原文</b>'
            with page.expect_download() as download:
                click('report')
            report=json.loads(download.value.path().read_text(encoding='utf8'))
            assert report['summary']['issue']==1 and report['summary']['ok']==2
            assert all('正向或负向答分点缺失' not in r['signals'] for r in report['rows'])
            assert [r['selected'] for r in report['distribution']]==[0,1,2]
            assert len(set(r['row'] for r in report['rows']))==3
            assert len(requests)==initial, 'local sampling must not submit edits or requests'
            click('open')
            page.locator('[data-a="nav:sample"]').click()
            assert page.locator('[data-spot="filter"][data-id="issue"] b').inner_text()=='1'
            click('configure')
            click('reset')
            select('mode','random')
            page.locator('#spAdvanced > summary').click()
            page.locator('[data-filter="tier"]').select_option(label='高')
            page.locator('[data-filter="dim"]').select_option(label='回复质量')
            assert 0<int(totals.first.inner_text())<500
            click('back')
            assert page.locator('[data-spot="filter"][data-id="issue"] b').inner_text()=='1'
            # Synthetic links in a local copy make the only high-tier target expand
            # to its own session, a two-turn source and a transitive source.
            draft=json.loads((ROOT/'assets/example.json').read_text(encoding='utf8'))
            draft['cases'][4]['turns'][1]['sources'].append('Session-004/T01')
            draft['cases'][3]['turns'][0]['sources']=['Session-001/T01']
            page.locator('[data-a="load"]').first.click()
            page.locator('#files').set_input_files(dict(name='draft.json',mimeType='application/json',
                buffer=json.dumps(draft,ensure_ascii=False).encode()))
            page.locator('[data-a="upload"]').click()
            page.locator('[data-a="upload"]').wait_for(state='hidden')
            assert page.evaluate('!!S.doc && !S.gold')
            page.locator('[data-a="nav:sample"]').click()
            initial=len(requests)
            page.locator('#spAdvanced > summary').click()
            page.locator('[data-filter="tier"]').select_option(label='高')
            select('scope','sessions')
            assert totals.first.inner_text()=='1'
            click('draw')
            page.locator('#spotPage .spResult summary').click()
            check_layout()
            assert '来源补入 3 轮' in page.locator('#spotPage .spResult summary').inner_text()
            with page.expect_download() as download:
                click('report')
            full=json.loads(download.value.path().read_text(encoding='utf8'))
            assert full['inclusionCounts']==dict(target=1,session=1,source=3)
            assert {r['key']:r['inclusion'] for r in full['rows']}=={
                'Session-001/T01':'来源补入','Session-004/T01':'来源补入','Session-004/T02':'来源补入',
                'Session-005/T01':'会话补入','Session-005/T02':'抽中目标'}
            assert full['summary']['all']==full['settings']['totalWithContext']==5
            assert sum(g['selected'] for g in full['distribution'])==1
            assert sum(g['totalWithContext'] for g in full['distribution'])==5
            assert sum(g['sourceAdded'] for g in full['distribution'] if not g['available'])==3
            assert len(requests)==initial
            # Missing columns are not missing values. Blank a real criterion in
            # a second row and verify that only this row carries the signal.
            source = make_grid(draft)[0][1]
            for head,good in [(PUBLIC_HEAD,public_row(source)),(HEAD,list(source))]:
                bad = good.copy()
                bad[0] = 'Session-002'
                if head == PUBLIC_HEAD:
                    bad[8:11] = ['N/A']*3
                else:
                    bad[8] = ''
                page.locator('[data-a="load"]').first.click()
                page.locator('#files').set_input_files(dict(name='sheet.json',mimeType='application/json',
                    buffer=json.dumps([head,good,bad],ensure_ascii=False).encode()))
                page.locator('[data-a="upload"]').click()
                page.locator('[data-a="upload"]').wait_for(state='hidden')
                page.locator('[data-a="nav:sample"]').click()
                assert totals.first.inner_text()=='2'
                click('draw')
                with page.expect_download() as download:
                    click('report')
                rows=json.loads(download.value.path().read_text(encoding='utf8'))['rows']
                assert {r['key']:'正向或负向答分点缺失' in r['signals'] for r in rows}=={
                    'Session-001/T01':False,'Session-002/T01':True}
            assert not faults, faults
            print('OK: local quotas, filters, no writes, decisions, export, guide, narrow layouts, '
                  'target and session inclusion, cross-session and transitive source counts')
        finally:
            browser.close()
            server.shutdown()


if __name__=='__main__':
    run()
