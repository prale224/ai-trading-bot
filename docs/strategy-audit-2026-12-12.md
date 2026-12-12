# YARVIS • dodatna provera 12. decembra 2026.

Javni podaci Revolut X EEA, sveće od 15 minuta. Svaki par ima 200 sveća za pripremu i dve nedelje po 672 sveće. Izbor od 28. novembra do 5. decembra, provera do 12. decembra. Sve granice su u 18 h UTC.

Svaka simulacija počinje sa 100 EUR i ulazi sa 25% kapitala. Provizija 0,09% i dodatni trošak izvršenja 0,05% po strani su pretpostavke. Stres test udvostručuje samo dodatni trošak izvršenja. Uslovi su pozitivan prinos, najmanje 10 trgovina i maksimalni pad do 5% u sva tri obračuna.

Dva finalista po paru odabrana su prema prvoj nedelji iz različitih grupa. Dodatna provera svih varijanti na istom periodu služi samo istraživanju. Rezultati se ne sabiraju. Ovo je simulacija bez naloga.

| EUR par | Pravilo | Izbor % | Broj trgovina | Provera % | Broj trgovina | Stres % | Prolaz |
|---|---|---:|---:|---:|---:|---:|---|
| ADA | band_return-20-50-45-1.5-0.015 | -0.28918 | 5 | -0.387 | 4 | -0.44907 | ne |
| ADA | false_break-20-60-45-1.5-0.015 | 0.34314 | 7 | 0.56243 | 7 | 0.46171 | ne |
| AVAX | trend-50-200-45-1-0.02 | -0.17407 | 3 | -1.56541 | 10 | -1.68786 | ne |
| AVAX | range_expansion-14-50-55-1-0.015 | 0.00887 | 2 | -0.60397 | 4 | -0.65346 | ne |
| BTC | pullback-12-48-50-1.5-0.015 | 0.0 | 0 | -0.19032 | 2 | -0.22771 | ne |
| BTC | false_break-20-60-45-1.5-0.015 | 0.04434 | 10 | -0.58634 | 8 | -0.68554 | ne |
| DOT | trend-20-50-45-1-0.02 | 0.93611 | 14 | -1.65055 | 22 | -1.93226 | ne |
| DOT | band_return-20-50-45-1-0.02 | 0.88478 | 2 | -0.17407 | 3 | -0.21146 | ne |
| ETH | breakout-10-40-55-1-0.015 | -0.58634 | 8 | 0.06208 | 14 | -0.11299 | ne |
| ETH | range_expansion-14-50-55-1.5-0.015 | -0.60397 | 4 | 0.64333 | 4 | 0.59275 | ne |
| LINK | squeeze-20-80-55-1-0.015 | 0.0 | 0 | 0.3256 | 3 | -0.39983 | ne |
| LINK | false_break-20-60-45-1.5-0.02 | 0.48069 | 6 | -0.91777 | 3 | -0.95459 | ne |
| LTC | squeeze-20-80-55-1.5-0.015 | 0.0 | 0 | 0.81132 | 3 | 0.76055 | ne |
| LTC | range_expansion-14-50-55-1-0.015 | -0.15987 | 3 | 0.57954 | 4 | 0.51661 | ne |
| NEAR | pullback-12-48-50-1-0.02 | 0.44141 | 1 | -1.09024 | 6 | -1.16403 | ne |
| NEAR | range_expansion-14-50-55-1-0.02 | 0.09203 | 7 | -0.44143 | 4 | -0.51247 | ne |
| PEPE | reversion-10-50-30-1.5-0.02 | 1.02901 | 21 | -0.21511 | 8 | -0.31482 | ne |
| PEPE | momentum-12-48-55-1-0.015 | 0.78409 | 20 | -3.55708 | 42 | -4.89798 | ne |
| SOL | pullback-12-48-50-1-0.015 | -0.29802 | 3 | -0.3886 | 2 | -0.42577 | ne |
| SOL | squeeze-20-80-55-1-0.015 | -0.30686 | 1 | -0.79533 | 5 | -0.86936 | ne |
| SUI | reversion-10-50-30-1.5-0.015 | 1.36267 | 24 | 0.04434 | 10 | -0.08072 | ne |
| SUI | vwap_reclaim-24-96-50-1.5-0.02 | 0.1332 | 2 | 0.40012 | 6 | 0.32466 | ne |

Od 528 kombinacija, 8 ima pozitivan rezultat u sva tri obračuna, a 0 prolazi sve kriterijume.

Primer ponavljanja selekcije dok je istorija dostupna u API-ju

`python -m tools.strategy_builder --symbol LINK-EUR --days 14 --holdout-days 7 --until 2026-12-12T18:00Z`

## Dodatne provere

Pravilo ADA false_break-20-60-45-1.5-0.015 na prethodnoj nedelji od 21. do 28. novembra imalo je 6 trgovina, −0,98197% neto i −1,06820% u stres testu. Provera je urađena naknadno na starijem periodu.

Na zajedničkom računu svih 11 parova isprobano je i 48 pravila pojedinačno. Kada istovremeno ima više signala, bira se najveći odnos obima prema prethodnih 20 sveća. Jedna pozicija u isto vreme. Nijedno pravilo nije imalo pozitivan rezultat u obe nedelje i u oba scenarija troškova.

## Modeli mašinskog učenja

Svaki model treniran je posebno za svaki par na prethodnih 7 dana, zatim proveren na narednih 7 dana. Postupak je ponovljen još jednom. Periodi provere odgovaraju kolonama izbora i provere iz prve tabele. Prva obuka počinje 21. novembra u 18 h UTC uz 200 ranijih sveća za indikatore. Podaci iz budućnosti nisu korišćeni za obuku. Isti datumi su već korišćeni za ispitivanje drugih pravila, pa rezultati ostaju istraživački.

Model procenjuje verovatnoću neto dobitka u najviše 8 sveća. Ulazak na narednom otvaranju, stop 1%, cilj 1,5%, zatvaranje posle dva sata ili na kraju nedelje. Testirana su tri praga za svaki model (0,45, 0,55 i 0,65). Troškovi kao gore. Provera na većim troškovima radi se u obe nedelje. Ispod je broj kombinacija po modelu, uključujući one bez ulaznih signala.

Parovi EUR — ADA, AVAX, BTC, ETH, LINK, LTC, PEPE, SOL, SUI

| Model | Kombinacije | Bez trgovina obe nedelje | Pozitivne obe nedelje | Prolaz sa stres testom |
|---|---:|---:|---:|---:|
| logit | 27 | 2 | 0 | 0 |
| forest | 27 | 5 | 0 | 0 |
| extra | 27 | 26 | 0 | 0 |
| boost | 27 | 2 | 0 | 0 |

Metode su lokalne implementacije u scikit-learn 1.8.0. Pregledani su i javni projekti [FreqAI](https://www.freqtrade.io/en/stable/freqai-parameter-table/), [Qlib](https://github.com/microsoft/qlib), [FinRL](https://github.com/AI4Finance-Foundation/FinRL) i [Chronos](https://github.com/amazon-science/chronos-forecasting). Rezultati ovde nisu rezultati pokretanja tih paketa.

Pokretanje testa sa lokalnim CSV podacima od 2.216 sveća po paru, do 12. decembra 2026. u 18 h UTC isključivo

`python -m tools.ml_replay ADA.long.csv ETH.long.csv`

