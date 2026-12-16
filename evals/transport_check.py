"""Measure three independent native sessions with synthetic, size-matched inputs."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import native_transport
from native_session import Native, observe_events
from launch import default_config, read_json

SIZES = {'author': 15000, 'blind': 4500, 'review': 55000}


def probe(cfg, role):
    native = Native(cfg['author'], cfg['reviewer'], 200)
    events = []
    unit = '小样材料。用户希望比较两地天气预报，说明哪天更适合出行。证据应同时覆盖温度与降雨情况，无法查证的天气信息应明确说明。'
    text = ''.join(f'样例{i:04d} {unit}\n' for i in range(1000))[:SIZES[role]]
    start = time.monotonic()
    def log(event, **kw):
        events.append(dict(event=event, t=round(time.monotonic()-start, 4), **kw))
    row = dict(role=role, chars=len(text), events=events, verified=False)
    try:
        with observe_events(log):
            result, receipt = native.call(role, '仅为输入长度与链路诊断，无需处理材料。只回复一个 JSON 对象 {"ok":true}。',
                                          {'sample': text, 'probe': role})
        row.update(verified=result == {'ok': True}, model=receipt['model'])
    except Exception as error:
        row['error'] = type(error).__name__
    times = {item['event']:item['t'] for item in events}
    row['first_s'] = (round(times['first_text']-times['request_sent'], 4)
                      if {'first_text','request_sent'} <= times.keys() else None)
    return row


def ready(data, cfg):
    rows = data['probes']
    return (data['transport'] == native_transport.mode() and len(rows) == len(SIZES)
            and {r['role'] for r in rows} == SIZES.keys()
            and all(r['verified'] and r['chars'] >= SIZES[r['role']]
                    and r['model'] == cfg['author' if r['role']=='author' else 'reviewer']
                    and r['first_s'] is not None and 0 <= r['first_s'] <= 40
                    and {'process_start','request_sent','first_text','response_end'}
                    <= {e['event'] for e in r['events']}
                    and not any(e.get('limited') or e['event'] in ('transport_fallback','native_error')
                                for e in r['events']) for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    cfg = read_json(default_config())
    with args.out.open('x', encoding='utf8') as f:
        with ThreadPoolExecutor(max_workers=len(SIZES)) as pool:
            data = dict(transport=native_transport.mode(), probes=list(pool.map(lambda r: probe(cfg,r), SIZES)))
        data['ready'] = ready(data, cfg)
        json.dump(data, f, indent=2)
        print(json.dumps(data))
    return 0 if data['ready'] else 1


if __name__ == '__main__':
    sys.exit(main())
