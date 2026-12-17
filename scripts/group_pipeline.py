"""Bounded, resumable fan-out of independent author, validation and blind work."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
import time

from blind_queue import BlindQueue, InvalidBlind
import performance
from native_session import InvalidPayload, Unavailable
from review_state import digest


def collect(engine, state, plan, examples):
    """Only this coordinator changes the durable state. Workers never wait for other workers."""
    frozen = state['frozen']
    limit = frozen['workers']
    capacity = {'author': frozen['author_workers'], 'blind': frozen['review_workers']}
    context = frozen['shared_context']
    # A global visible fact cannot be attributed before the session offsets are known.
    early = len(plan) > 1 and not state.get('visible') and state['purpose'] != 'holdout'
    saved = dict(zip(state.get('draft_group_ids', []), state.get('draft_groups', []), strict=True))
    failed = state.setdefault('failed_groups', {})
    queue = BlindQueue(state)
    sealed = queue.sealed
    numbers = range(1, len(plan) + 1)
    if (len(saved) != len(state.get('draft_groups', [])) or not set(saved).issubset(numbers)
            or not set(failed) <= {str(i) for i in numbers if i not in saved}
            or not set(sealed) <= {str(i) for i in saved}):
        raise ValueError('分组保存记录与冻结计划不一致')
    for i, doc in saved.items():
        if state['draft_digests'].get(str(i)) != digest(doc):
            raise ValueError('分组底稿摘要不一致')
    waiting = deque(i for i in numbers if i not in saved and str(i) not in failed)
    retries = deque()
    pending, interrupted = {}, {}
    available = time.monotonic()

    def isolated(i):
        # Frozen input and group number determine the cache key, never completion order.
        return dict(state, _pipeline_group=i, receipt_hashes=dict(state.get('receipt_hashes', {})),
                    qa_proofs={})

    def show():
        engine.progress(state, '并行出题与盲审', len(saved)+len(failed), len(plan))

    def accept(i, doc):
        saved[i] = doc
        ids = sorted(saved)
        state.update(draft_group_ids=ids, draft_groups=[saved[k] for k in ids])
        stamp = digest(doc)
        state.setdefault('draft_digests', {})[str(i)] = stamp
        engine.store.save(state, '分组原稿已保存', dict(group=i, turns=plan[i-1]['turns'], content=stamp))
        if len(ids) == 1:
            performance.milestone(engine.store, state, 'draft_ready')
        if len(ids) == len(plan):
            performance.milestone(engine.store, state, 'authored')
        if early:
            queue.add(i, doc)
        show()

    def accept_blind(stamp, local):
        engine.merge_receipts(state, local)
        records = local['qa_proofs']['blind']
        completed = queue.accept(stamp, records, saved)
        state['blind_groups_done'] = sorted(map(int, sealed))
        state['blind_group_turns'] = sum(len(x['proofs']) for x in sealed.values())
        # Store one atomic checkpoint per request, including all partial groups.
        engine.store.save(state, '盲审回执已保存', dict(batch=stamp, turns=len(records), completed=completed))
        if completed and len(sealed) == len(completed):
            performance.milestone(engine.store, state, 'blind_ready')

    if early:
        for i in sorted(saved):
            queue.add(i, saved[i])
        queue.restore()
    show()
    # A local preflight never consumes a model slot. The shared window applies
    # the live (possibly reduced) limit at actual request admission.
    with (ThreadPoolExecutor(max_workers=limit) as workers,
          ThreadPoolExecutor(max_workers=capacity['author']) as checks):
        def submit(i, owner, step, queued):
            kind, action = step
            executor = checks if kind == 'check' else workers
            future = executor.submit(performance.scheduled, queued, i, action)
            pending[future] = (i, owner, kind)

        def refill():
            busy = {role:sum(kind == role for _,_,kind in pending.values()) for role in capacity}
            while sum(busy.values()) < limit:
                author = busy['author'] < capacity['author']
                blind = busy['blind'] < capacity['blind']
                if author and retries:
                    submit(*retries.popleft())
                    busy['author'] += 1
                    continue
                authoring = bool(waiting or retries or any(kind != 'blind' for _,_,kind in pending.values()))
                ticket = queue.take(authoring) if blind and early else None
                if ticket:
                    stamp, groups, batch, ready, fresh = ticket
                    if fresh:
                        engine.store.save(state, '登记盲审请求', dict(batch=stamp, groups=groups, turns=len(batch)))
                    local = isolated(groups)
                    local['_blind_ticket'] = stamp
                    submit(groups[0], local, ('blind', partial(engine.blind_items, local, batch)), ready)
                    busy['blind'] += 1
                elif author and waiting:
                    i = waiting.popleft()
                    steps = engine._author_steps(state, isolated(i), plan, i, context, examples)
                    submit(i, steps, next(steps), available)
                    busy['author'] += 1
                else:
                    # Only wake for a batching deadline if a model slot is free.
                    if blind and queue.wake is not None:
                        return max(0.0, queue.wake - time.monotonic())
                    break
            return None

        timeout = refill()
        while pending:
            done, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
            for future in done:
                i, owner, kind = pending.pop(future)
                try:
                    result = future.result()
                except (Unavailable, ValueError, OSError) as exc:
                    # A broken request is recoverable on resume. Finish the other
                    # chains first, without accepting partial QA or resetting clocks.
                    if kind == 'blind':
                        groups = owner['_pipeline_group']
                        if isinstance(exc, (InvalidBlind, InvalidPayload)) and len(groups) > 1:
                            queue.split(owner['_blind_ticket'])
                            engine.store.save(state, '混合盲审回执无效，分组隔离复核', dict(groups=groups))
                            continue
                        for group in groups:
                            interrupted.setdefault(group, exc)
                    else:
                        interrupted.setdefault(i, exc)
                    continue
                if kind == 'blind':
                    accept_blind(owner['_blind_ticket'], owner)
                    continue
                try:
                    step = owner.send(result)
                except StopIteration as finished:
                    if finished.value is None:
                        show()  # Exhausted submission budget for this group only.
                    else:
                        accept(i, finished.value)
                else:
                    task = (i, owner, step, time.monotonic())
                    if step[0] == 'author':
                        retries.append(task)
                    else:
                        submit(*task)
            timeout = refill()

    if interrupted:
        i = min(interrupted)
        groups = '、'.join(map(str,sorted(interrupted)))
        raise Unavailable('第'+groups+'组中断，已保存其他组进度。'+str(interrupted[i])) from interrupted[i]
    if queue.pending or queue.free or queue.partial:
        raise ValueError('盲审仍有未完成的请求或分组')
    if failed:
        errors = '；'.join(f'第{i}组 {failed[str(i)]}' for i in sorted(map(int,failed)))
        state.update(status='author_rejected', error='分组未通过，禁止整批放行。'+errors)
        engine.store.save(state, '分组出题结束，仍有未通过的组', dict(failed=failed, saved=sorted(saved)))
        return None
    if set(saved) != set(numbers) or (early and len(sealed) != len(plan)):
        raise ValueError('分组原稿或独立盲审未收齐')
    return [saved[i] for i in numbers]
