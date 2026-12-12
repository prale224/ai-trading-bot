# YARVIS • provera duže istorije • 12. decembar 2026.

Simulacije bez naloga. Osam pravila odabrano je naknadno među 528 kombinacija. Prve dve nedelje na kojima su pronađena nisu nezavisna potvrda. U svim testovima početni saldo je 100 jedinica valute para. Jedna pozicija koristi 25% raspoloživog salda pri ulasku. Po strani se računa 0,09% provizije i 0,05% dodatnog troška izvršenja. Stres scenario povećava samo dodatni trošak na 0,10%. Troškovi su pretpostavke. Pad je meren po zatvaranjima sveća.

## Revolut X EEA • EUR

Raniji period od 21. do 28. novembra 2026. ima šest negativnih kombinacija, jednu bez trgovine i jednu pozitivnu. Granice su u 18 h UTC. SUI band_return-20-50-45-1-0.02 u tri odvojene nedelje do 12. decembra daje +0,25962%, +0,09203% i +0,26657%. Neprekidno za 21 dan daje +0,61941% uz 15 trgovina, 7 dobitnih, pad 1,54645% i +0,41817% uz veće troškove. To je manje od 10 trgovina u svakoj nedelji. Test nema stvarna izvršenja ni podatke o dubini knjige naloga.

## Binance spot • USDT • kalendarska 2025.

Odvojena provera na drugoj berzi i u drugoj valuti. [Mesečne arhive od 15 minuta](https://data.binance.vision/?prefix=data/spot/monthly/klines/) od decembra 2024. do decembra 2025. Period pripreme je decembar 2024. Model LightGBM 4.6.0 se obučava svakog meseca na prethodnih 28 dana za svaku valutu posebno. Cilj je neto dobitak u najviše 8 sveća. Stop 1%, cilj 1,5%. Granice 0,45, 0,55 i 0,65 se odnose na izlaz modela. Svaki red je nezavisna simulacija.

| Par | Pravilo | Ranija nedelja EUR % | 2025. USDT % | Trgovine | Pad % | Stres USDT % |
|---|---|---:|---:|---:|---:|---:|
| ADA | false_break-20-60-45-1.5-0.015 | -0.98197 | -21.58444 | 282 | 22.88207 | -26.85221 |
| ADA | LightGBM 0.45 | — | -62.80429 | 1493 | 63.44955 | -74.42395 |
| ADA | LightGBM 0.55 | — | -16.03994 | 317 | 16.51788 | -24.07061 |
| ADA | LightGBM 0.65 | — | -3.53678 | 26 | 3.93169 | -3.96841 |
| DOT | band_return-20-50-45-1-0.015 | -0.30686 | -26.97917 | 362 | 28.76976 | -34.63451 |
| DOT | band_return-20-50-45-1.5-0.015 | -0.30686 | -15.32452 | 186 | 16.2737 | -19.05828 |
| DOT | band_return-20-50-45-1.5-0.02 | -0.30686 | -18.30341 | 185 | 18.30341 | -21.60161 |
| DOT | vwap_reclaim-24-96-50-1-0.02 | -0.91777 | -16.3486 | 243 | 17.19253 | -20.30663 |
| DOT | vwap_reclaim-24-96-50-1.5-0.02 | -0.91777 | -12.10295 | 132 | 12.49188 | -13.53794 |
| DOT | LightGBM 0.45 | — | -57.05342 | 1218 | 57.49368 | -68.4206 |
| DOT | LightGBM 0.55 | — | -15.78754 | 274 | 16.31843 | -21.23724 |
| DOT | LightGBM 0.65 | — | -1.78736 | 34 | 2.84613 | -2.42105 |
| SUI | band_return-20-50-45-1-0.02 | 0.25962 | -25.55459 | 315 | 26.06677 | -31.92456 |
| SUI | vwap_reclaim-24-96-50-1.5-0.02 | 0.0 | -11.47098 | 154 | 12.67748 | -14.71757 |
| SUI | LightGBM 0.45 | — | -67.48889 | 1583 | 67.82061 | -78.31041 |
| SUI | LightGBM 0.55 | — | -19.50295 | 239 | 20.57982 | -24.85087 |
| SUI | LightGBM 0.65 | — | -2.70066 | 21 | 3.11532 | -3.42055 |

## Nedeljni izbor na osnovu dnevnih cena

Binance spot USDT za BTC, ETH, SOL, ADA, DOT i SUI. Svakih sedam dana bira se najveći prinos u prethodnih 30 dana među parovima koji ispunjavaju filter. Ako nema kandidata, saldo ostaje u gotovini. Ulaz na sledećem otvaranju. Pozicija se ne vraća na 25% dok se par ne promeni. Godine počinju nezavisno. Godina 2026. pokriva januar–novembar. Filteri su cena iznad 50-dnevnog proseka, proboj 20-dnevnog maksimuma sa izlazom ispod 10-dnevnog minimuma ili pozitivan 60-dnevni prinos.

| Filter | Godina | Neto % | Trgovine | Pad % | Stres % |
|---|---|---:|---:|---:|---:|
| trend | 2024 | 29.9612 | 14 | 20.6884 | 29.4865 |
| trend | 2025 | 4.1562 | 12 | 16.1374 | 3.8419 |
| trend | 2026 | -12.637 | 13 | 14.5963 | -12.9112 |
| breakout | 2024 | 56.7084 | 5 | 12.7411 | 56.4683 |
| breakout | 2025 | -1.418 | 5 | 14.1199 | -1.5396 |
| breakout | 2026 | -12.4307 | 4 | 20.1154 | -12.5085 |
| momentum | 2024 | 27.8675 | 17 | 21.9661 | 27.3068 |
| momentum | 2025 | 3.1609 | 12 | 9.1553 | 2.8499 |
| momentum | 2026 | -22.9247 | 13 | 23.3832 | -23.159 |

Nijedna varijanta nije odobrena za trgovanje. Lokalna reprodukcija iz korena projekta sa ulazima opisanim u zaglavljima modula koristi `python -m tools.year_replay` i `python -m tools.daily_research`. Izvor dnevnih podataka je [Binance klines](https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&startTime=1688169600000&limit=1000). Sirovi podaci nisu deo repozitorijuma.
