# Taryfy Enea w czasie: źródła i założenia

Dane: [`eanalizer/data/enea_tariffs.csv`](../eanalizer/data/enea_tariffs.csv) - składniki **netto** taryf G11, G12 i G12w od 1.01.2021, każdy z datami obowiązywania i identyfikatorem źródła z tabel niżej. Stan na 2.01.2027.

## Plik danych

| Kolumna | Znaczenie |
| --- | --- |
| `skladnik` | np. `energia_taryfowa`, `siec_zmienna`, `mocowa`, `vat` |
| `grupa` | taryfa; puste = wszystkie |
| `strefa` | nazwa strefy; puste = wszystkie |
| `wariant` | fazy, próg rocznego zużycia, okres rozliczeniowy, rodzaj limitu itp. |
| `valid_from`, `valid_to` | pierwszy i ostatni dzień obowiązywania |
| `wartosc_netto`, `jednostka` | stawka bez VAT; dla `vat` procent, dla `limit_zamrozenia` kWh |
| `akcyza_w_cenie` | dla cen energii: `1` = akcyza już w cenie, `0` = trzeba ją doliczyć |
| `prowizoryczne` | `1` = stawka niezatwierdzona |
| `zrodlo`, `strona` | identyfikatory źródeł i strona pliku PDF albo artykuł |

Okresy jednego składnika nie mogą mieć luk ani się nakładać (pilnuje tego test). Limitów dla ogrodów działkowych (ROD) nie uwzględniono.

## Jak liczona jest cena

- energia = (cena + akcyza, jeśli nie ma jej w cenie) × (1 + VAT)
- dystrybucja = (sieciowa zmienna + jakościowa + OZE + kogeneracyjna) × (1 + VAT)
- opłaty stałe = (sieciowa stała + mocowa + przejściowa + abonament) × (1 + VAT)

| Okres | Zasada |
| --- | --- |
| do 31.12.2022 | cena z taryfy |
| 1.01-31.12.2023 | do limitu (3000 / 3600 / 4000 kWh) ceny energii i stawki sieciowe oraz jakościowa z 2022 r.; powyżej 0,6930 zł/kWh i stawki bieżące |
| 1.01-30.06.2024 | jak wyżej, limit od zera: 1500 / 1800 / 2000 kWh; powyżej niższa z cen: 0,6930 albo taryfowa |
| 1.07.2024-31.12.2025 | niższa z cen: 0,5000 albo taryfowa (osobno w każdej strefie), bez limitu kWh |
| od 1.01.2026 | cena z taryfy |

Opłaty OZE, kogeneracyjna, mocowa i przejściowa nie były zamrożone. Mocowa wynosiła 0 zł od 1.07.2024 do 30.06.2025.

- **VAT**: 5% w 2022 r., poza tym 23%. Zakłada umowę kompleksową.
- **Akcyza**: 0,005 zł/kWh; gospodarstwa domowe były zwolnione w 2022 r.
- **Abonament**: w dystrybucji 3,84 / 1,92 / 0,64 / 0,32 zł/mies. netto (okres 1 / 2 / 6 / 12 mies.) do 30.09.2026, potem 0. W sprzedaży od 2.12.2026: 5,30 zł, prosument 7,94 zł.

## Założenia i przybliżenia

1. **2023 r., ponad limit, strefy tanie** (G12 noc, G12w poza szczytem): przyjęto dosłownie 0,6930 zł/kWh, choć cena taryfowa była niższa. Reguła „niższa z cen” weszła w życie dopiero 31.12.2023 (U2760), a taryfa S23 pkt 5.3 podaje ponad limitem wprost cenę maksymalną. Wcześniej ustawa U2243 (art. 3 ust. 4) kazała stosować ceny umowne tylko wtedy, gdy ich średnia z miesiąca, ważona zużyciem w strefach, była niższa od maksymalnej; program tego nie uwzględnia (dotyczy miesięcy ponad limitem z ok. 90% poboru w taniej strefie). Nie potwierdzono tego fakturą.
2. **Podział limitu na strefy**: limit obejmuje łączne zużycie, a kolejności nie określono. Przyjęto kolejność godzin; godzina, w której limit się kończy, jest dzielona. Sprzedawca zna tylko odczyty, więc faktura może dzielić limit proporcjonalnie.
3. **Stała opłata sieciowa**: stawka z 2022 r. do dnia wyczerpania limitu włącznie, potem bieżąca. Ustawa mówi tylko o „zużyciu wynoszącym maksymalnie” limit.
4. **Net-billing**: limit zużywa pobór z sieci po bilansowaniu godzinowym.
5. **Net-metering**: limit zużywa energia po opuście (U2127 art. 8 ust. 2), znana dopiero po rozliczeniu całego okresu. Energia do opłacenia jest dzielona między lata proporcjonalnie do poboru strefy, a limit brany proporcjonalnie do miesięcy objętych analizą. Ceny i stała opłata sieciowa są średnią ważoną udziałem energii w limicie.
6. **Miesiąc ze zmianą stawki stałej**: średnia ważona dniami. Miesiące częściowo objęte analizą liczone są w całości.
7. **Limit w 2023 r.**: wyższe wartości z ustawy U1785 obowiązywały za cały rok, więc wcześniejszych (2000 / 2600 / 3000) nie ma w danych. Nie ma też proporcjonalnego limitu dla licznika założonego w trakcie roku.
8. **Styczeń 2021**: taryfa dystrybucyjna 2021 weszła 1.02.2021, więc stawki sieciowe, jakościowa i abonament są z taryfy 2020.
9. **Energia od 1.01.2027 jest prowizoryczna**: taryfa sprzedaży na 2027 r. nie jest zatwierdzona, do tego czasu obowiązuje dotychczasowa (S27K).
10. **Godziny stref G12** (22-6 i 13-15) pochodzą ze strony Enei (STR); taryfa pozostawia wybór operatorowi, więc dla lat 2021-2025 to założenie. Starsze liczniki bez zmiany czasu latem przesuwają strefy o godzinę.
11. Od 1.01 do 1.03.2022 taryfa zawierała akcyzę mimo zwolnienia; nie ustalono, czy Enea to skorygowała (0,005 zł/kWh netto).
12. **Poza modelem**: obniżka 12% za 2023 r. (R1847 § 50b), upust 10% za oszczędzanie (U2127 art. 15) i oferty rynkowe.

## Źródła

### Sprzedaż

| id | tytuł | decyzja / numer | URL | data |
|---|---|---|---|---|
| S21 | Taryfa ENEA S.A. 2021 | DRE.WRE.4211.57.7.2020.KKu | https://bip.ure.gov.pl/download/3/12950/EneaTaryfa.pdf | 9.12.2020 |
| S22 | Taryfa ENEA S.A. 2022 | DRE.WRE.4211.63.8.2021.KKu | https://bip.ure.gov.pl/download/3/14361/ENEASA.pdf | 17.12.2021 |
| S22Z | Zmiana taryfy 2022 (zwolnienie z akcyzy) | DRE.WRE.4211.3.7.2022.KKu | https://bip.ure.gov.pl/download/3/14653/ENEASA.pdf | 15.02.2022 |
| S23 | Taryfa ENEA S.A. 2023 | DRE.WRE.4211.71.9.2022.MBa | https://bip.ure.gov.pl/download/3/16140/ENEA.pdf | 17.12.2022 |
| S23Z | Zmiana 2023 (wyższe limity) | DRE.WRE.4211.48.3.2023.AKr3 | https://bip.ure.gov.pl/download/3/17558/ENEASAwPoznaniu.pdf | 18.10.2023 |
| S24 | Taryfa ENEA S.A. 2024 | DRE.WRE.4211.61.13.2023.AKr3 | https://bip.ure.gov.pl/download/3/17816/Enea.pdf | 15.12.2023 |
| S24A | Zmiana: I poł. 2024 | DRE.WRE.4211.10.2.2024.AKr3 | https://bip.ure.gov.pl/download/3/17976/Enea.pdf | 30.01.2024 |
| S24B | Zmiana: od 1.07.2024 | DRE.WRE.4211.31.11.2024.JTr | https://bip.ure.gov.pl/download/3/18555/ENEA.pdf | 28.06.2024 |
| S25C | Zmiana: od 1.10.2025 | DRE.WRE.4211.38.12.2025.MKa4/AKr3 | https://bip.ure.gov.pl/download/3/20034/ENEASA.pdf | 30.09.2025 |
| S26 | Taryfa ENEA S.A. 2026 | DRE.WRE.4211.51.8.2025.TG | https://bip.ure.gov.pl/download/3/20341/Enea.pdf ; https://enea.pl/media/6583/taryfa-energii-elektrycznej-dla-odbiorcow-w-grupie-taryfowej-g-od-01012026-r.pdf | 17.12.2025 |
| S26A | Zmiana taryfy Enea Sprzedaż (abonament) | DRE.WRE.4211.40.2026.TG | https://bip.ure.gov.pl/download/3/21254/EneaSprzedaz.pdf ; data 2.12.2026: https://ebok-cieplo.enea.pl/media/10938/zmiana-taryfy-dla-energii-elektrycznej-dla-odbiorcow-z-grup-taryfowych-g-obowiazuje-od | 17.11.2026 |
| S27K | Komunikat URE o taryfach 2027 (postępowanie Enea Sprzedaż w toku) | - | https://ure.gov.pl/pl/urzad/informacje-ogolne/aktualnosci/13572,Prezes-Urzedu-Regulacji-Energetyki-zatwierdzila-taryfy-na-sprzedaz-przesyl-i-dys.print | 18.12.2026 |

### Dystrybucja (ENEA Operator)

| id | tytuł | decyzja / numer | URL | data |
|---|---|---|---|---|
| D20 | Taryfa 2020 (stosowana do 31.01.2021) | DRE.WPR.4211.96.5.2019.KKu | https://bip.ure.gov.pl/download/3/11793/EneaOperator.pdf | 17.12.2019 |
| D21 | Taryfa 2021 | DRE.WPR.4211.67.11.2020.KKu | https://bip.ure.gov.pl/download/3/13071/EneaOperator.pdf | 8.01.2021 |
| D22 | Taryfa 2022 | DRE.WPR.4211.58.8.2021.KKu | https://bip.ure.gov.pl/download/3/14357/ENEAOperator.pdf | 17.12.2021 |
| D23 | Taryfa 2023 (rozdz. 9 = stawki 2022) | DRE.WRE.4211.69.14.2022.JCz/WŻ | https://bip.ure.gov.pl/download/3/16135/ENEAOperator.pdf | 17.12.2022 |
| D23A | Zmiana (budujący dom) | DRE.WRE.4211.8.3.2023.AKr3 | https://bip.ure.gov.pl/download/3/16521/ENEAOperator.pdf | 13.02.2023 |
| D23B | Zmiana (wyższe limity) | DRE.WRE.4211.55.3.2023.AKr3 | https://bip.ure.gov.pl/download/3/17560/ENEAOperatorSpzoowPoznaniu.pdf | 18.10.2023 |
| D24 | Taryfa 2024 | DRE.WRE.4211.60.10.2023.MKa4 | https://bip.ure.gov.pl/download/3/17805/EneaOperator.pdf | 15.12.2023 |
| D24A | Zmiana: mrożenie I poł. 2024 | DRE.WRE.4211.9.2.2024.MKa4/ASa1 | https://bip.ure.gov.pl/download/3/17980/EneaOperator.pdf | 30.01.2024 |
| D25W | Taryfa 2025 (wyciąg operatora; pełna: https://bip.ure.gov.pl/download/3/19079/ENEAOperator.pdf) | DRE.WRE.4211.46.9.2024.MKa4 | https://operator.enea.pl/media/2155/wyciag-z-taryfy-dla-uslug-dystrybucji-energii-elektrycznej-enea-operator-sp-z-oo | 16.12.2024 |
| D26W | Taryfa 2026 (wyciąg od 1.01; pełna: https://bip.ure.gov.pl/download/3/20348/ENEAOperator.pdf) | DRE.WRE.4211.52.11.2025.TG | https://operator.enea.pl/media/3265/3-umowy-i-rozliczenia/enea-operatorwyciag-z-taryfy01012026-31122026pdf.pdf | 17.12.2025 |
| D26J | Zmiana opłaty jakościowej od 1.02.2026 | - | https://operator.enea.pl/media/3817/uslugi-dystrybucyjne/zmiana-taryfy-w-zakresie-oplaty-jakosciowej-od-1-lutego-2026rpdf | 2026 |
| PSE26 | Taryfa PSE - stawka jakościowa | DRE.WPR.4211.1.4.2026.BTS | https://bip.ure.gov.pl/download/3/20436/PSE.pdf | 16.01.2026 |
| D26X | Wyciąg od 1.10.2026 (bez abonamentu) | - | https://operator.enea.pl/media/5191/enea-operatorwyciag-z-taryfy01102026-31122026pdf.pdf | 1.10.2026 |
| D27 | Taryfa 2027 | DRE.WRE.4211.34.2026.TG | https://bip.ure.gov.pl/download/3/21395/EneaOperator.pdf ; brutto: https://operator.enea.pl/media/5450/eneaoperatorinformacja-stawkach-brutto01012027-31122027pdf.pdf | 17.12.2026 |

### Akty prawne

| id | akt | numer | URL | data |
|---|---|---|---|---|
| U2127 | Ustawa z 7.10.2022 (zamrożenie cen i dystrybucji) | Dz.U. 2022 poz. 2127, t.j. 2024 poz. 1288 | https://api.sejm.gov.pl/eli/acts/DU/2024/1288/text.pdf | 7.10.2022 |
| U2243 | Ustawa z 27.10.2022 (cena maksymalna) | Dz.U. 2022 poz. 2243, t.j. 2024 poz. 1622 | https://api.sejm.gov.pl/eli/acts/DU/2024/1622/text.pdf | 27.10.2022 |
| U1785 | Ustawa podnosząca limity 2023 | Dz.U. 2023 poz. 1785 | https://api.sejm.gov.pl/eli/acts/DU/2023/1785/text.pdf | 16.08.2023 |
| U2760 | Ustawa przedłużająca mrożenie na I poł. 2024 | Dz.U. 2023 poz. 2760 | https://api.sejm.gov.pl/eli/acts/DU/2023/2760/text.pdf | 7.12.2023 (ogł. 22.12.2023, w życie 31.12.2023) |
| U859 | Ustawa o bonie energetycznym (500 zł/MWh; mocowa 0 zł) | Dz.U. 2024 poz. 859 | https://api.sejm.gov.pl/eli/acts/DU/2024/859/text.pdf | 23.05.2024 |
| U1831 | Przedłużenie do 30.09.2025; mocowa 0 zł I poł. 2025 | Dz.U. 2024 poz. 1831 | https://api.sejm.gov.pl/eli/acts/DU/2024/1831/text.pdf | 27.11.2024 (ogł. 11.12.2024) |
| U1302 | Przedłużenie do 31.12.2025 | Dz.U. 2025 poz. 1302 | https://api.sejm.gov.pl/eli/acts/DU/2025/1302/text.pdf | 12.09.2025 (ogł. 29.09.2025) |
| R1847 | Rozp. MKiŚ z 9.09.2023 (§ 50b, obniżka 12%) | Dz.U. 2023 poz. 1847 | https://api.sejm.gov.pl/eli/acts/DU/2023/1847/text.pdf | 9.09.2023 |
| R1182 | Rozp. ME z 3.09.2026 (abonament) | Dz.U. 2026 poz. 1182 | https://api.sejm.gov.pl/eli/acts/DU/2026/1182/text.pdf | 3.09.2026 |
| A412 | Ustawa o podatku akcyzowym (t.j.) | Dz.U. 2026 poz. 412 (też 2023 poz. 1542) | https://api.sejm.gov.pl/eli/acts/DU/2026/412/text.pdf | 12.03.2026 |
| V775 | Ustawa o VAT (t.j.) | Dz.U. 2025 poz. 775 | https://api.sejm.gov.pl/eli/acts/DU/2025/775/text.pdf | 21.05.2025 (ogł. 16.06.2025) |
| V1570 | Ustawa o VAT (t.j.), art. 146db | Dz.U. 2023 poz. 1570 | https://api.sejm.gov.pl/eli/acts/DU/2023/1570/text.pdf | 7.07.2023 (ogł. 9.08.2023) |
| V2350 | Rozp. MF, VAT 5% od 1.01.2022 | Dz.U. 2021 poz. 2350 | https://api.sejm.gov.pl/eli/acts/DU/2021/2350/text.pdf | 17.12.2021 (ogł. 20.12.2021) |
| V196 | Ustawa, VAT 5% od 1.02.2022 | Dz.U. 2022 poz. 196 (przedłużenia: 1137, 1488) | https://api.sejm.gov.pl/eli/acts/DU/2022/196/text.pdf | 13.01.2022 (ogł. 27.01.2022) |

### Daty wejścia w życie i inne

| id | dokument | URL |
|---|---|---|
| RAP21 | Raport ENEA S.A. za I kw. 2021, pkt 8.1.4: taryfa OSD od 1.02.2021, sprzedaż od 1.01.2021 | https://cdn-netpr.pl/file/attachment/1925211/6c/pozostale_informacje_do_rozszerzonego_skonsolidowanego_raportu_enea_s_a_za_pierwszy_kwartal_2021_roku_sig_sig_sig_sig.pdf |
| RAP22 | Sprawozdanie Zarządu ENEA za 2022, pkt 10.1.4.1: zmiana taryfy sprzedaży od 2.03.2022 | https://cdn-netpr.pl/file/mediakit/2421049/51/sprawozdanie_zarzadu_z_dzialalnosci_enea_s_a_i_gk_enea_za_2022_r_.pdf |
| SR22 | URE, średnie ceny sprzedawców z urzędu (G11 2022 = 0,4140; Informacja nr 46/2022) | https://www.ure.gov.pl/pl/energia-elektryczna/ceny-wskazniki/10600,Laczne-srednie-ceny-energii-elektrycznej-wynikajace-z-taryf-sprzedawcow-z-urzedu.html |
| STR | Enea, strefy godzinowe grup taryfowych | https://ebok-cieplo.enea.pl/dla-domu/oferta/mozliwe-grupy-taryfowe-i-strefy-godzinowe |

Pliki `taryfy/ENEA-2026.pdf` i `taryfy/ENEA_Operator-2026.pdf` w repozytorium to taryfy S26 i pełna D26W.
