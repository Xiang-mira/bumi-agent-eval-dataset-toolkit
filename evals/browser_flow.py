"""Optional interactive regression. Run with playwright and local Edge installed."""
import sys
import json
import threading
from unittest.mock import patch
import time
from contextlib import ExitStack
import argparse
import tempfile
import zipfile
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from inspector import Server
from inspector_work import REPO, example
from dataset_io import HEAD, make_grid, read_json, save
from copy import deepcopy


def large_demo(path):
    """Create a predictable synthetic table without user data."""
    template = read_json(ROOT / 'assets' / 'example.json')['cases'][1]
    cases = []
    for i in range(1, 501):
        case = deepcopy(template)
        case['sample_id'] = f'Session-{i:03}'
        turn = case['turns'][0]
        turn['text'] = f'第{i}次排练，' + turn['text']
        if i in (3, 250, 500):
            turn['points'] = {'reply': [['回应喜悦。', '忽略喜悦。']]}
            turn.pop('basis', None)
        if i in (3,250,500):
            turn['points']['reply'][0][1]='回应喜悦'  # 标点差异不应掩盖重复条款
        cases.append(case)
    save(path, [HEAD] + [row for _, row in make_grid({'cases': cases})])
    return path


def main(args):
    with Server(0, args.repo) as http, ExitStack() as cleanup, tempfile.TemporaryDirectory() as work, sync_playwright() as driver:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        cleanup.callback(http.shutdown)
        scratch = Path(work)
        browser = driver.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(viewport={'width': 1376, 'height': 920}, accept_downloads=True)
        page.set_default_timeout(9000)
        faults = []
        page.on('pageerror', lambda exc: faults.append(str(exc)))
        page.on('dialog', lambda dlg: dlg.accept())
        page.goto(http.origin, wait_until='networkidle')

        def wait(condition="typeof waiting!=='undefined' && !waiting && !!S"):
            end = time.monotonic() + 20
            while not page.evaluate(condition):
                if time.monotonic() > end:
                    raise RuntimeError(page.locator('body').inner_text()[-600:])
                page.wait_for_timeout(80)

        def click(key):

            page.locator(f'[data-a="{key}"]:visible').first.click()
            wait()
            if page.locator('#modal[open] .inline-error').count():
                assert not page.locator(
                    '#modal .inline-error').inner_text(), page.locator('#modal .inline-error').inner_text()

        def download(key):
            with page.expect_download() as event:
                click(key)
            path = scratch / event.value.suggested_filename
            event.value.save_as(path)
            return path

        def upload(filepath, merge=False):
            click('return' if merge else 'load')
            page.locator('#files').set_input_files(filepath)
            click('merge' if merge else 'upload')
            wait(
                "!waiting && (!document.querySelector('#modal').open || !!document.querySelector('[data-a=commit]'))")

        def inspect(s):
            return page.evaluate(s)

        wait()
        assert inspect("active==='data' && S.gold && S.rows.length===500 && S.report.coverage.sessions===104")
        assert inspect("S.rows[0][1][0]==='Session-001' && S.rows[499][1][0]==='Session-104'")
        assert inspect("S.doc.legacy_archive.source_rows.every(r=>r.format==='gold' && r.values.length===12)")
        assert inspect("S.rows.every((r,i)=>S.rowIdentity[i][1]===S.doc.legacy_archive.source_rows[i].values[11])")
        assert inspect("S.report.coverage.scenes['个性化记忆']===100 && S.report.coverage.normal_requests===440")
        page.locator('#sc').select_option('个性化记忆')
        assert inspect("visible().length===100")
        page.locator('#sc').select_option('')
        assert page.locator('[data-a="demo-fix"]').count()==0
        if args.screenshot:
            page.screenshot(path=str(args.screenshot))
        click('downloads')
        original = download('download:gold')
        assert original.read_bytes() == (ROOT / 'assets' / 'gold-500.xlsx').read_bytes()
        for _ in range(8):
            click('nextPage')
        click('row:499')
        assert inspect("sel===499 && current.t.text===S.rows[499][1][5]")
        click('nav:stats')
        assert '会话长度' in page.locator('main').inner_text()
        click('nav:export')
        assert page.locator('[data-a="download:formal"]').is_disabled()
        upload(ROOT / 'assets' / 'example.json')
        assert not inspect('S.gold')
        click('load')
        click('demo')
        assert inspect("active==='data' && S.gold && S.rows.length===500 && sel===0 && offset===0")
        print('OK: gold preset, 104 sessions, 500 turns, original download, pagination and reload')
        # Exercise the issue editor on an isolated faulty fixture, never on the gold source.
        fixture = scratch / 'editor-fixture.json'
        save(fixture, example())
        upload(fixture)
        assert inspect('S.blocked') >= 5
        assert page.locator('.pick.on').inner_text().find('DIFF-03') >= 0
        click('nav:export')
        assert page.locator('[data-a="download:formal"]').is_disabled()
        click('nav:issues')
        page.locator('[data-k="difficulty"]').select_option('中')
        click('save')
        click('retain')
        click('commit')
        assert inspect('S.doc.cases[3].turns[1].difficulty') == '中'
        assert not inspect('S.report.issues.some(i=>i.code==="DIFF-03")')
        click('undo')
        assert inspect('S.doc.cases[3].turns[1].difficulty') == '高'
        click('redo')
        click('issue:0')
        assert inspect('issues[ix].code') == 'BR-02'
        page.locator('[data-k="condition-1"]').select_option('unique|met')
        click('save')
        click('retain')
        click('commit')
        assert not inspect('S.report.issues.some(i=>i.code==="BR-02")')
        click('nav:history')
        assert page.locator('#app details').count() == 4
        click('nav:issues')
        click('handoff')
        handoff = download('order')
        with zipfile.ZipFile(handoff) as z:
            assert '修订单.md' in z.namelist() and 'draft.json' in z.namelist()
            assert json.loads(z.read('history/selected.json'))
        click('nav:stats')
        assert 'web_search' in page.locator('main').inner_text()
        print('OK: demo, actual correction, branch, history, handoff, coverage')
        click('nav:data')
        click('batch')
        assert page.locator('input[name="tool"]').count() == 19
        page.locator('#timezone').fill('Asia/Tokyo')
        click('applyBatch')
        click('commit')
        assert inspect("S.doc.batch.timezone") == 'Asia/Tokyo'
        click('case')
        page.locator('#goal').fill('让用户按题面核算可以再借几本书。')
        click('applyCase:0')
        click('commit')
        assert inspect('S.doc.cases[0].task_goal').startswith('让用户')
        click('tab:points')
        page.locator('[data-k="no-reply-0"]').fill('报错剩余额度，或额外添加解释。')
        click('save')
        click('retain')
        click('commit')
        assert inspect('S.doc.cases[0].turns[0].points.reply[0].no').startswith('报错')
        print('OK: tool permissions, completion fields, paired criteria')
        save(fixture, example(False))
        upload(fixture)
        assert inspect('S.blocked') == 0
        click('nav:data')
        click('row:1')
        page.locator('[data-k="reply"]').fill('太好啦！以后出门就方便了。')
        page.locator('[data-k="review"]').fill('可以简短地回应喜悦，别把好消息理解成寻物请求。')
        click('save')
        click('commit')
        assert inspect("S.report.issues.filter(i=>i.code==='LINK-01').length") == 2
        click('nav:issues')
        for n in range(2):
            click('review')
            page.locator('#decision').fill('已经复核用户原话和依赖轮，存放位置不变，来源有效。')
            click('decide')
        assert not inspect('S.blocked')
        click('downloads')
        working = download('download:work')
        upload(working)
        assert inspect('S.kind') == 'paired' and not inspect('S.blocked')
        click('nav:export')
        click('preflight')
        assert inspect('S.ready'), inspect('S.report.issues')
        package = download('download:formal')
        with zipfile.ZipFile(package) as z:
            assert z.namelist()==['agent-001.json']
            assert len(json.loads(z.read('agent-001.json'))['cases']) == 6
        upload(package)
        assert inspect('S.kind') == 'platform' and not inspect('S.canEdit')
        upload(working)
        assert not inspect('S.mismatch') and not inspect('S.ready')
        print('OK: review dependencies, reload, preflight, whole-batch export, import')
        d = example(False)
        d['cases'][1]['turns'][0]['review'] = '提醒位置固定，用户分享喜悦，应自然接话。'
        file = scratch / 'revised.json'
        save(file, d)
        click('downloads')
        upload(file, True)
        click('commit')
        assert inspect('S.history.length') == 1
        click('downloads')
        report = download('download:report')
        upload(report)
        assert inspect('S.kind') == 'report'
        upload(ROOT / 'evals' / 'reminder.json')
        assert inspect('S.kind') == 'platform'
        click('nav:export')
        click('preflight')
        assert inspect("S.receipt.packages.length") == 1 and not inspect('S.ready')
        with patch.dict('os.environ', BUMI_LESSONS_DIR=str(scratch/'learning')):
            from lessons import checklist
            bad = read_json(ROOT / 'assets' / 'reminder-draft.json')
            bad['cases'][0]['turns'][0]['difficulty'] = '低'
            save(scratch/'lesson-input.json', bad)
            upload(scratch/'lesson-input.json')
            click('nav:issues')
            page.locator('[data-k="difficulty"]').select_option('高')
            click('save')
            click('retain')
            click('commit')
            click('nav:history')
            assert not checklist()
            click('remember')
            assert checklist(['提醒管理'])[0]['code'] == 'DIFF-03'
            assert not inspect('S.lessonCandidates.length')
            print('OK: author feedback, confirmed revision, next-batch checklist')
        if args.large_demo:
            upload(large_demo(scratch / 'demo-500.json'))
            assert inspect('S.rows.length') == 500
            assert not inspect("S.report.issue_counts['DIFF-02']")  # 平表不含定档依据，允许纯回复
            assert inspect("S.report.issue_counts['POINT-03']") == 3
            page.locator('#q').fill('Session-003')
            assert 'Session-003' in page.locator('#picks').inner_text()
            click('nav:data')
            click('nextPage')
            assert inspect('sel') == 60
            print('OK: 500-turn synthetic demo, filters, pagination')
        for w in [1440, 1050, 765, 390]:
            page.set_viewport_size({'width': w, 'height': 860})
            for tab in ['issues', 'data', 'history', 'stats', 'export']:
                click('nav:' + tab)
                assert inspect('document.documentElement.scrollWidth <= innerWidth+1'), (w, tab)
        assert not faults, faults
        print('OK: merge, report, platform upload, responsive layout, no browser errors')
        browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=REPO)
    parser.add_argument('--channel', default='msedge')
    parser.add_argument('--screenshot', type=Path, help='保存内置示例的检测器预览图')
    parser.add_argument('--large-demo', action='store_true', help='Check filtering and pagination on 500 synthetic turns')
    main(parser.parse_args())
