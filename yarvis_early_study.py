"""Forward-only observation of quiet markets. No account or order interface."""
from collections import Counter, deque
import time, json, os
from yarvis_snapshot_radar import book_depth, relative_volume, matches_symbol
from yarvis_research import STABLE, PROTECTED


class EarlyStudy:
    def __init__(self, path=None):
        self.history = {}
        self.pending = {}
        self.open = {}
        self.cool = {}
        self.last = self.next_probe = 0
        self.stats = Counter()
        self.groups = {}
        self.latest = {}
        self.rotation = deque()
        self.turnover = {}
        self.scanned = {}
        self.priority = {}
        self.path = path
        self.last_exit = {}
        self.unpriced = {}
        self.recovery = {}
        self.saved = None
        self.counts = Counter()
        if path and os.path.isfile(path):
            with open(path, encoding='utf8') as stream:
                snapshot = json.load(stream)
            self.groups = {k:Counter(v) for k,v in snapshot['groups'].items()}
            self.last_exit = snapshot['last_exit']
            self.counts.update(snapshot['counts'])
            self.unpriced.update(snapshot.get('unpriced',{}))
            self.recovery.update(snapshot.get('recovery',{}))
            self.open.update(snapshot['open'])
            self.pending.update(snapshot['pending'])
            self.cool.update(snapshot['cool'])
            self.last = snapshot['last']
            self.next_probe = snapshot['next_probe']
            self.rotation.extend(snapshot['rotation'])
            self.saved = True

    def checkpoint(self):
        if not self.path:
            return
        try:
            with open(self.path+'.tmp','w',encoding='utf8') as out:
                json.dump(dict(groups=self.groups, counts=self.counts, last_exit=self.last_exit,
                               unpriced=self.unpriced, recovery=self.recovery,
                               open=self.open, pending=self.pending, cool=self.cool,
                               last=self.last, next_probe=self.next_probe, rotation=list(self.rotation)),
                          out,allow_nan=False)
            os.replace(self.path+'.tmp',self.path)
            self.saved = True
        except (OSError,ValueError):
            self.saved = False

    def invalidate(self, record):
        self.counts[record[-1]+'_invalid'] += 1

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
            for record in [*self.open.values(), *self.pending.values()]:
                self.invalidate(record)
            self.history.clear()
            self.turnover.clear()
            self.unpriced.update(self.open)
            self.open.clear()
            self.pending.clear()
        self.last = stamp
        for pool in (self.pending, self.open, self.history):
            for s in pool.keys()-quotes.keys():
                if pool is not self.history:
                    self.invalidate(pool[s])
                if pool is self.open:
                    self.unpriced[s] = pool[s]
                del pool[s]
                if pool is not self.history:
                    self.stats['gaps'] += 1
        quiet = set()
        scores = {}
        self.turnover = {s:v for s,v in self.turnover.items() if s in quotes}
        self.scanned = {s:t for s,t in self.scanned.items() if stamp-t<600000}
        for s,q in quotes.items():
            base, currency = s.split('-')
            if base in STABLE | PROTECTED or currency not in ('USD','EUR') or q.get('excluded_from_strategy'):
                continue
            if s in self.unpriced:
                # The path during the outage is unknown. Price a separate forced exit.
                start, ask, group = self.unpriced[s]
                bid = q['bid']
                if not 0 < bid <= q['ask'] < float('inf'):
                    continue
                net = 100*(bid*.9986/(ask*1.0014)-1)
                row = self.recovery.setdefault(group,dict(n=0,total_pct=0.))
                row['n'] += 1
                row['total_pct'] += net
                row['last'] = dict(symbol=s,entry_ms=start,exit_ms=stamp,net_pct=round(net,5),
                                   entry_ask=ask,exit_bid=bid)
                print('YARVIS_GAP_EXIT',group,json.dumps(row['last']),flush=True)
                self.cool[s] = stamp+300000
                del self.unpriced[s]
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
                    g['gain'] += max(0,net)
                    g['loss'] += max(0,-net)
                    reason = 'target' if net>=2 else 'stop' if net<=-1.5 else 'timeout'
                    g[reason] += 1
                    self.last_exit[group] = dict(symbol=s,entry_ms=start,exit_ms=stamp,
                        ask=ask,bid=q['bid'],net_pct=round(net,5),reason=reason)
                    print('YARVIS_EARLY_EXIT',group,json.dumps(self.last_exit[group]),flush=True)
            if s in self.pending:
                ready, group = self.pending[s]
                if stamp > ready:
                    del self.pending[s]
                    if stamp-ready <= 15000 and q['spread_bps'] <= 15:
                        self.open[s] = (stamp, q['ask'], group)
                        self.counts[group+'_entries'] += 1
                    else:
                        self.stats['skipped'] += 1
            h = self.history.setdefault(s, deque(maxlen=80))
            h.append((stamp,q['bid']))
            volume = q.get('quote_volume_24h')
            if not q.get('volume_estimated') and isinstance(volume,(int,float)) and volume>0:
                vol = self.turnover.setdefault(s,deque(maxlen=32))
                vol.append((stamp,volume))
                while vol and stamp-vol[0][0]>70000:
                    vol.popleft()
            else:
                self.turnover.pop(s,None)
            while h and stamp-h[0][0] > 70000:
                h.popleft()
            if (h and stamp-h[0][0] >= 60000 and 1 <= q['bid']/h[0][1] <= 1.003
                    and q['spread_bps'] <= 15 and s not in self.open and s not in self.pending
                    and stamp >= self.cool.get(s,0)):
                quiet.add(s)
                # Change in rolling turnover is a proxy, never a substitute for closed candles.
                vol = self.turnover.get(s)
                change = ((vol[-1][1]/vol[0][1]-1)*10000 if vol and
                          stamp-vol[0][0]>=60000 else 0)
                ticks = [y[1]-x[1] for x,y in zip(h,list(h)[1:])]
                up = sum(t>0 for t in ticks)
                down = sum(t<0 for t in ticks)
                score = min(20,max(change,0)) + 2*min(4,up) - 2*down - q['spread_bps']/2
                scores[s] = (score,up,down,change)
        self.stats['quiet_now'] = len(quiet)
        self.checkpoint()
        if stamp < self.next_probe or not quiet:
            return
        self.next_probe = stamp+20000
        self.rotation = deque(s for s in self.rotation if s in quiet)
        self.rotation.extend(sorted(quiet-set(self.rotation)))
        choices = [s for s in self.rotation if stamp-self.scanned.get(s,-600000)>=120000]
        if not choices:
            return
        self.counts['rounds_v3'] += 1
        ranked = self.counts['rounds_v3'] % 4 != 0
        s = max(choices,key=lambda sym:scores[sym][0]) if ranked else choices[0]
        self.rotation.remove(s)
        self.scanned[s] = stamp
        score, up, down, change = scores[s]
        self.priority = dict(symbol=s,ranked=ranked,up_ticks=up,down_ticks=down,
                             turnover_change_bps=round(change,4),score=round(score,4))
        self.latest = self.probe(s, stamp, fetch)
        vol = self.latest.get('candles_value')
        depth = self.latest.get('order-book_value')
        if 'PUBLIC_HTTP_429' in self.latest.values():
            self.next_probe = stamp+120000
            self.stats['backoffs'] += 1
        if vol is None or not depth:
            self.stats['incomplete'] += 1
            self.checkpoint()
            return
        group = 'pressure' if vol >= 1.5 and depth['bid_quote'] >= 1.5*depth['ask_quote'] else 'control'
        if group=='pressure':
            # New cohort. Reject dust books, keep legacy outcomes separate.
            group = 'pressure_v3' if min(depth['bid_quote'],depth['ask_quote'])>=100 and depth['age_ms']<=3000 else 'thin'
        else:
            group = 'control_v3'
        self.latest['group'] = group
        self.counts[group+'_observations'] += 1
        ready = int(time.time()*1000)
        if 0 <= ready-stamp <= 15000:
            self.pending[s] = (ready, group)
        self.checkpoint()

    def report(self):
        return dict(mode='PAPER_ONLY', execution_allowed=False, as_of_ms=self.last,
                    gap_exit_only=self.recovery, awaiting_quote=len(self.unpriced),
                    selection=self.priority,version=3,checkpoint_ok=self.saved, counts=dict(self.counts), last_exit=self.last_exit,
                    open_by_group={key:sum(rec[-1]==key for rec in self.open.values())
                                   for key in ('pressure_v3','control_v3','thin','pressure','control')},
                    stats=dict(self.stats), latest=self.latest, pending=len(self.pending),
                    open=len(self.open), groups={k:dict(v,profit_factor=v['gain']/v['loss'] if v['loss'] else None,mean_net_pct=v['net_sum_pct']/v['closed'])
                                                for k,v in self.groups.items()})
