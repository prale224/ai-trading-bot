"""Forward-only observation of quiet markets. No account or order interface."""
from collections import Counter, deque
import time
from yarvis_snapshot_radar import book_depth, relative_volume, matches_symbol
from yarvis_research import STABLE, PROTECTED


class EarlyStudy:
    def __init__(self):
        self.history = {}
        self.pending = {}
        self.open = {}
        self.cool = {}
        self.last = self.next_probe = 0
        self.stats = Counter()
        self.groups = {}
        self.latest = {}
        self.rotation = deque()

    def probe(self, symbol, stamp, fetch):
        end = stamp // 300000 * 300000
        result = {'symbol': symbol, 'stamp': stamp}
        for kind, params, parser in [
            ('candles', dict(interval=5, since=end-3900000, until=end), relative_volume),
            ('order-book', {}, book_depth)
        ]:
            try:
                raw = fetch(kind+'/'+symbol, dict(params, region='EEA'), True)
                meta = raw.get('metadata', {})
                if not matches_symbol(meta.get('symbol', symbol), symbol):
                    result[kind] = 'WRONG_SYMBOL'
                    continue
                if kind == 'order-book':
                    from datetime import datetime
                    ts = meta.get('timestamp')
                    if isinstance(ts, str):
                        parsed = datetime.fromisoformat(ts.replace('Z','+00:00'))
                        if parsed.tzinfo is not None:
                            meta['timestamp'] = int(parsed.timestamp()*1000)
                    for side in ('bids','asks'):
                        for row in raw.get('data',{}).get(side,[]):
                            row.setdefault('price', row.get('p'))
                            row.setdefault('quantity', row.get('q'))
                value, status = parser(raw, int(time.time()*1000))
                result[kind] = status
                if value is not None:
                    result[kind+'_value'] = value
                    self.stats[kind] += 1
            except Exception as exc:
                result[kind] = str(exc) if str(exc).startswith('PUBLIC_HTTP_') else type(exc).__name__
                if result[kind] == 'PUBLIC_HTTP_429':
                    break
        return result

    def tick(self, quotes, stamp, now, fetch):
        if not 0 <= now-stamp <= 15000 or stamp <= self.last:
            self.stats['stale'] += 1
            return
        if stamp-self.last > 15000:
            self.stats['gaps'] += len(self.open)+len(self.pending)
            self.history.clear()
            self.open.clear()
            self.pending.clear()
        self.last = stamp
        for pool in (self.pending, self.open, self.history):
            for s in pool.keys()-quotes.keys():
                del pool[s]
                if pool is not self.history:
                    self.stats['gaps'] += 1
        quiet = set()
        for s,q in quotes.items():
            base, currency = s.split('-')
            if base in STABLE | PROTECTED or currency not in ('USD','EUR') or q.get('excluded_from_strategy'):
                continue
            if s in self.open:
                start, ask, group = self.open[s]
                net = 100*(q['bid']*.9986/(ask*1.0014)-1)
                if net >= 2 or net <= -1.5 or stamp-start >= 900000:
                    del self.open[s]
                    self.cool[s] = stamp+300000
                    g = self.groups.setdefault(group, Counter())
                    g['closed'] += 1
                    g['wins'] += int(net > 0)
                    g['net_sum_pct'] += net
            if s in self.pending:
                ready, group = self.pending[s]
                if stamp > ready:
                    del self.pending[s]
                    if stamp-ready <= 15000 and q['spread_bps'] <= 15:
                        self.open[s] = (stamp, q['ask'], group)
                    else:
                        self.stats['skipped'] += 1
            h = self.history.setdefault(s, deque(maxlen=80))
            h.append((stamp,q['bid']))
            while h and stamp-h[0][0] > 70000:
                h.popleft()
            if (h and stamp-h[0][0] >= 60000 and 1 <= q['bid']/h[0][1] <= 1.003
                    and q['spread_bps'] <= 15 and s not in self.open and s not in self.pending
                    and stamp >= self.cool.get(s,0)):
                quiet.add(s)
        self.stats['quiet_now'] = len(quiet)
        if stamp < self.next_probe or not quiet:
            return
        self.next_probe = stamp+60000
        self.rotation = deque(s for s in self.rotation if s in quiet)
        self.rotation.extend(sorted(quiet-set(self.rotation)))
        s = self.rotation.popleft()
        self.latest = self.probe(s, stamp, fetch)
        vol = self.latest.get('candles_value')
        depth = self.latest.get('order-book_value')
        if vol is None or not depth:
            self.stats['incomplete'] += 1
            return
        group = 'pressure' if vol >= 1.5 and depth['bid_quote'] >= 1.5*depth['ask_quote'] else 'control'
        ready = int(time.time()*1000)
        if 0 <= ready-stamp <= 15000:
            self.pending[s] = (ready, group)

    def report(self):
        return dict(mode='PAPER_ONLY', execution_allowed=False, as_of_ms=self.last,
                    stats=dict(self.stats), latest=self.latest, pending=len(self.pending),
                    open=len(self.open), groups={k:dict(v,mean_net_pct=v['net_sum_pct']/v['closed'])
                                                for k,v in self.groups.items()})
