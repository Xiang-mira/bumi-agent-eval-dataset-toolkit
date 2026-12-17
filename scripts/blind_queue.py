"""Pool independent blind rows while preserving request membership across crashes."""
from collections import defaultdict, deque
import time

import batch_plan
import evidence
from fast_checks import pack
from review_state import digest, flatten

# These are bounds on voluntary batching delay only. They do not reserve model
# slots or postpone final dispatch once the last author/check has finished.
NEW_GROUP_WAIT = 2.0
TAIL_WAIT = 15.0
MAX_WAIT = 30.0


class InvalidBlind(ValueError):
    """An invalid model payload, never a transport, receipt or storage failure."""


class BlindQueue:
    def __init__(self, state):
        self.limit = state['limit']
        self.sealed = state.setdefault('group_blind', {})
        self.partial = state.setdefault('blind_partial', {})
        self.pending = state.setdefault('blind_pending', {})
        self.views = {}
        self.component = {}
        self.context = {}
        self.ready = {}
        self.last = {}
        self.started = set(map(int, self.sealed)) | set(map(int, self.partial))
        self.free = {}
        self.fixed = deque()
        self.wake = None

    def add(self, i, doc):
        if str(i) in self.sealed:
            return
        self.context[i] = batch_plan.blind_context(doc)
        self.ready[i] = time.monotonic()
        done = self.partial.get(str(i), {})
        if not set(done) <= set(flatten(doc)):
            raise ValueError('已保存的部分盲审与分组题号不一致')
        # Form components before excluding completed rows. A removed source must
        # never make its remaining dependents appear independent.
        for n, block in enumerate(evidence.blind_components(doc, skip=done)):
            for local, view in block:
                key = (i, local)
                self.views[key] = view
                self.component[key] = (i, n)
                self.free[key] = None

    def _stamp(self, keys):
        return digest([(key, self.views[key]) for key in keys])

    def _claim(self, keys):
        if (not 0 < len(keys) <= self.limit or any(k not in self.free for k in keys)
                or len({self.component[k] for k in keys}) != len(keys)
                or len({self.context[i] for i,_ in keys}) != 1):
            raise ValueError('盲审请求的题号重复、存在依赖或共享条件不一致')
        now = time.monotonic()
        for k in keys:
            del self.free[k]
            self.started.add(k[0])
            self.last[k[0]] = now

    def restore(self):
        if not set(map(int, self.partial)) <= set(self.ready):
            raise ValueError('部分盲审没有对应的分组原稿')
        # A call may already have a receipt in the ledger when its coordinator
        # dies. Exact membership and ordering recover that cache key.
        for stamp, members in self.pending.items():
            keys = [tuple(k) for k in members]
            self._claim(keys)
            if self._stamp(keys) != stamp:
                raise ValueError('恢复盲审的输入或顺序与登记请求不符')
            self.fixed.append((stamp, keys))

    def _select(self, authoring):
        self.wake = None
        pools = defaultdict(lambda: defaultdict(list))
        for key in self.free:
            pools[self.context[key[0]]][self.component[key]].append(key)
        now = time.monotonic()
        for components in pools.values():
            batches = pack(list(components.values()), self.limit)

            def deadline(key):
                i = key[0]
                return (min(self.ready[i] + MAX_WAIT, self.last.get(i, self.ready[i]) + TAIL_WAIT)
                        if i in self.started else self.ready[i] + NEW_GROUP_WAIT)
            # On a timer, choose the bin that actually contains the oldest due
            # member. Equal-size bins may contain different groups.
            oldest = min((k for b in batches for k in b), key=deadline)
            due = deadline(oldest)
            if not authoring or not self.started or due <= now:
                return next(b for b in batches if oldest in b)
            full = next((b for b in batches if len(b) == self.limit), None)
            if full:
                return full
            self.wake = min(self.wake or due, due)
        return None

    def take(self, authoring):
        if self.fixed:
            stamp, keys = self.fixed.popleft()
            fresh = False
        else:
            keys = self._select(authoring)
            if not keys:
                return None
            self._claim(keys)
            stamp = self._stamp(keys)
            self.pending[stamp] = [list(k) for k in keys]
            fresh = True
        groups = tuple(dict.fromkeys(i for i,_ in keys))
        return (stamp, groups, [(k,self.views[k]) for k in keys],
                min(self.ready[i] for i in groups), fresh)

    def split(self, stamp):
        """Isolate an invalid mixed response once. Never retry a bad single-group payload."""
        by_group = defaultdict(list)
        for i, key in self.pending.pop(stamp):
            by_group[i].append((i,key))
        if len(by_group) < 2:
            raise ValueError('单组盲审不得再次拆分')
        for keys in by_group.values():
            part = self._stamp(keys)
            self.pending[part] = [list(k) for k in keys]
            self.fixed.append((part, keys))

    def accept(self, stamp, records, saved):
        """Commit all members together. A group completes only on exact coverage."""
        keys = [tuple(k) for k in self.pending[stamp]]
        if set(keys) != set(records) or len(keys) != len(records):
            raise ValueError('盲审返回的分组或题号不完整')
        for key in keys:
            i, local = key
            proof = records[key]
            if (proof['group'] != i or proof['input'] != digest(self.views[key])
                    or local in self.partial.get(str(i), {})):
                raise ValueError('分组盲审重复或与原始输入不一致')
            self.partial.setdefault(str(i), {})[local] = proof
        completed = []
        for i in dict.fromkeys(i for i,_ in keys):
            proofs = self.partial[str(i)]
            if set(proofs) == set(flatten(saved[i])):
                self.sealed[str(i)] = dict(source=digest(saved[i]), proofs=self.partial.pop(str(i)))
                completed.append(i)
        del self.pending[stamp]
        return completed
