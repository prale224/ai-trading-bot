"""Offline research. Oct 2024-Nov 2026 UTC months.
Each pair: prior month US spot ETF net flows through day 25 ($M),
then next calendar month USD return (%). Revised history, no vintage data.
https://farside.co.uk/bitcoin-etf-flow-all-data/
https://farside.co.uk/ethereum-etf-flow-all-data/
https://portfolioslab.com/symbol/BTC-USD
https://portfolioslab.com/symbol/ETH-USD
"""
DATA = {"BTC-USD":[[341.4,10.89],[3073.1,37.42],[6165.1,-3.23],[4789.1,9.7],[4696.4,-17.69],[-2621,-2.09],[-806.4,14.11],[2261.3,11.11],[5390,2.42],[3769.7,8.01],[5843.2,-6.49],[-970.9,5.38],[2981.4,-3.96],[4223.9,-17.51],[-3559.2,-3.18],[-804.3,-10.11],[-117.1,-14.85],[-433.5,1.87],[1525.5,11.85],[2488.7,-3.58],[-990.4,-20.46],[-3611.6,7.35],[234.3,25.05],[3049.8,6.36],[2699.2,-7.3],[-313.5,-23.13]],"ETH-USD":[[-103.8,-3.32],[19.1,47.38],[593.6,-10.15],[1938.7,-0.91],[146.8,-32.23],[267.4,-18.53],[-390,-1.55],[-14.1,41],[278.4,-1.71],[1082.2,48.75],[5124.3,18.76],[3232.7,-5.6],[-140.4,-7.24],[554,-22.2],[-1561,-0.84],[-563.9,-17.44],[-15.5,-19.79],[-333.4,7.07],[59,7.28],[539.7,-11.19],[-299.7,-21.7],[-459.9,18.55],[337.4,32.6],[1235,8.78],[876.6,-16.07],[-1175.8,-26.15]]}

def simulate(rows, rule, fee):
    equity = peak = 1.
    active = False
    dd = entries = months = wins = 0
    for i, (flow, change) in enumerate(rows):
        target = {'inflow': flow > 0, 'outflow': flow < 0, 'hold': True}[rule]
        if target != active:
            equity *= 1-fee
            entries += int(target)
            active = target
        if active:
            months += 1
            wins += int(change > 0)
            equity *= 1+change/100
            if i == len(rows)-1:
                equity *= 1-fee
        peak = max(peak,equity)
        dd = min(dd,equity/peak-1)
    return round(100*(equity-1),2),round(100*dd,2),entries,months,wins

if __name__ == '__main__':
    for s, rows in DATA.items():
        assert len(rows)==26
        for rule in ('inflow','outflow','hold'):
            print(s,rule,simulate(rows,rule,.0025),'double',simulate(rows,rule,.005)[0],
                  'through 2025',simulate(rows[:15],rule,.0025)[0],
                  '2026',simulate(rows[15:],rule,.0025)[0])

    btc = DATA['BTC-USD']
    cuts = {"20":[95,2075.5,5105,5354,2938.7,-878.5,-996,-801.6,3636.4,2282.8,5770.9,-972.4,3460.7,3737.2,-3775.3,-298.2,727.3,-994,1425,1903.4,-784.3,-2268.8,427.2,2090.4,313.4,-64.8,-4137],"23":[99.5,2483.1,6600.4,5127.5,4178.7,-941.4,-912.9,1439.3,5390,2633.4,5485.7,-1190,2993.8,4133.3,-3536.9,-629,-117.1,-1197.8,1592.2,2474.3,-990.4,-2450.9,474.4,2397.9,2374,-313.5,-4706.7],"25":[341.4,3073.1,6165.1,4789.1,4696.4,-2621,-806.4,2261.3,5390,3769.7,5843.2,-970.9,2981.4,4223.9,-3559.2,-804.3,-117.1,-433.5,1525.5,2488.7,-990.4,-3611.6,234.3,3049.8,2699.2,-313.5,-5391.1],"27":[1201.5,3073.1,6145.3,4976.4,4238.8,-3654.7,-635.1,2261.3,5775.4,4497.6,5843.2,-801.4,2563.1,4373.2,-3538.1,-1080.2,-257.7,-206.6,1128.7,2225.5,-2057.4,-4056.1,222.7,3524.3,2699.2,-27.2,-5780.1]}
    assert cuts['25'][:-1] == [f for f,r in btc]
    for day, flows in cuts.items():
        sample = [(f,r) for f,(_,r) in zip(flows,btc)]
        print(day,simulate(sample,'inflow',.0025))
    for n in (1,2):
        best = sorted([r for f,r in btc if f>0],reverse=True)[:n]
        print('neutralized',best,simulate([(f,0 if r in best else r) for f,r in btc],'inflow',.0025))
