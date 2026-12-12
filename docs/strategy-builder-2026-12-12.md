# YARVIS Strategy Builder v2 • 12. decembar 2026.

Simulacija na javnim Revolut X EEA cenama. Nijedan od osam finalista nije prošao sve kriterijume. Nema naloga ni stvarne zarade.

Za svaki EUR par uzeto je 200 početnih sveća za indikatore, zatim 7 dana za izbor i 7 dana za proveru. Granice u UTC su 28. novembar, 5. i 12. decembar u 18 h. Interval je 15 minuta. Svaka simulacija počinje sa 100 EUR, jedna pozicija koristi 25% kapitala. Pretpostavljena provizija je 0,09% po strani, dodatni trošak izvršenja 0,05% po strani, u stres testu 0,10%. Ovo nisu izmereni troškovi naloga.

Od 48 varijanti po paru odabrane su dve najbolje iz različitih grupa prema neto rezultatu prve nedelje, uz manji pad kao dodatni kriterijum. Rezultat bez trgovina može biti bolje rangiran od gubitka, ali ne može proći proveru. U sva tri testa traže se pozitivan rezultat, najmanje 10 trgovina i pad do 5%. To je istraživački filter, bez statističke potvrde.

| Par | Pravilo | Izbor % | Provera % | Trgovine na proveri | Stres % |
|---|---|---:|---:|---:|---:|
| BTC | false_break-20-60-45-1.5-0.015 | 0.04434 | -0.58634 | 8 | -0.68554 |
| BTC | pullback-12-48-50-1.5-0.015 | 0.0 | -0.19032 | 2 | -0.22771 |
| ETH | breakout-10-40-55-1-0.015 | -0.58634 | 0.06208 | 14 | -0.11299 |
| ETH | range_expansion-14-50-55-1.5-0.015 | -0.60397 | 0.64333 | 4 | 0.59275 |
| PEPE | reversion-10-50-30-1.5-0.02 | 1.02901 | -0.21511 | 8 | -0.31482 |
| PEPE | momentum-12-48-55-1-0.015 | 0.78409 | -3.55708 | 42 | -4.89798 |
| SOL | pullback-12-48-50-1-0.015 | -0.29802 | -0.3886 | 2 | -0.42577 |
| SOL | squeeze-20-80-55-1-0.015 | -0.30686 | -0.79533 | 5 | -0.86936 |

Prethodnih 16 varijanti zadržalo je identične rezultate na prvom periodu. Stara selekcija je na ETH izabrala dva proboja sa +0,06208% i +0,36118% na proveri. Na PEPE je izabrala dve varijante sa −0,21511%. Nova selekcija je na PEPE uključila i momentum sa −3,55708%. Proširenje nije dosledno poboljšalo rezultate.

## Ponavljanje dok su podaci dostupni

```sh
python -m tools.strategy_builder --self-test
python -m tools.strategy_builder --symbol ETH-EUR --days 14 --holdout-days 7 --until 2026-12-12T18:00Z
```

Ostali simboli su BTC-EUR, SOL-EUR i PEPE-EUR. Ako izvor više nema sve sveće, program odbija seriju.

## CFD

Tehnički test na sintetičkim podacima. Samo kupovina bez poluge i zatvaranje na kraju svake sesije. CSV mora sadržati timestamp sa vremenskom zonom, open, high, low, close, volume. Potrebne su kompletne sesije sa istim brojem sveća. Program ne proverava berzanski kalendar za izostavljene cele dane. Indikatori koriste i prethodne sesije. Troškovi u primeru su ilustrativni, bez modela minimalne provizije ili promenljivog spreda.

```sh
python -m tools.strategy_builder --csv bars.csv --cfd-session America/New_York,09:30,26 --days 14 --holdout-days 7 --fee 0.001 --friction 0.002
```

## Literatura

- [Hudson i Urquhart, tehnička pravila za kripto](https://doi.org/10.1007/s10479-019-03357-1)
- [Wen i saradnici, momentum i preokret tokom dana](https://doi.org/10.1016/j.najef.2022.101733)
- [Moskowitz, Ooi i Pedersen, trend na terminskim tržištima](https://www.aqr.com/insights/research/journal-article/time-series-momentum)

Parametri su eksperimentalni. Radovi ne potvrđuju ove konkretne signale na 15 minuta.
