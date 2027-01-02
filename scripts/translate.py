import polib

translations = {
    "Energy data analyzer.": "Analizator danych energetycznych.",
    "List of single data files to analyze.": "Lista pojedynczych plikow z danymi do analizy.",
    "Path to the directory with .csv files.": "Sciezka do katalogu z plikami .csv.",
    "Specifies the energy tariff for a single analysis (default: G11).": "Okresla taryfe energetyczna dla pojedynczej analizy (domyslnie: G11).",
    "Start date of the analysis (format YYYY-MM-DD).": "Data poczatkowa analizy (format RRRR-MM-DD).",
    "End date of the analysis (format YYYY-MM-DD).": "Data koncowa analizy (format RRRR-MM-DD).",
    "Capacity of the physical storage in kWh (e.g., 10.0).": "Pojemnosc fizycznego magazynu w kWh (np. 10.0).",
    "Efficiency of the physical storage (round-trip, default: 0.90, i.e., 90%%).": "Sprawność magazynu fizycznego (round-trip, domyslnie: 0.90, czyli 90%%).",
    "Path to the CSV file with hourly simulation results.": "Sciezka do pliku CSV z wynikami symulacji godzinowej.",
    "Path to the CSV file with aggregated daily data.": "Sciezka do pliku CSV z zagregowanymi danymi dziennymi.",
    "Calculates the optimal storage capacity.": "Oblicza optymalna pojemnosc magazynu.",
    "Use real RCE prices instead of fixed tariff prices.": "Uzyj rzeczywistych cen RCE zamiast stalych cen taryfowych.",
    "Enables calculations for the virtual net-metering storage.": "Wlacza obliczenia dla wirtualnego magazynu net-metering.",
    "Coefficient for energy returned in net-metering (default: 0.8).": "Wspolczynnik dla energii oddawanej w net-meteringu (domyslnie: 0.8).",
    "Runs a comparison of all available tariffs for the given period.": "Uruchamia porównanie wszystkich dostępnych taryf dla zadanego okresu.",
    "Enables verbose mode for tariff comparison.": "Włącza tryb szczegółowy dla porównania taryf.",
    "No .csv files found for processing in: {}": "Nie znaleziono plikow .csv do przetworzenia w: {}",
    "Found {} files to process:": "Znaleziono {} plikow do przetworzenia:",
    "Total loaded {} records.": "Lacznia wczytano {} rekordow.",
    "No data in the given date range for further analysis.": "Brak danych w podanym zakresie dat do dalszej analizy.",
    "Settles costs in the net-billing system (prosumer deposit valued at RCEm/RCE market prices).": "Rozlicza koszty w systemie net-billing (depozyt prosumencki wyceniany po cenach rynkowych RCEm/RCE).",
    "Valuation of exported energy in net-billing: rcem (monthly price, default) or rce (hourly prices, from 07.2024).": "Wycena energii oddanej w net-billingu: rcem (cena miesieczna, domyslnie) lub rce (ceny godzinowe, od 07.2024).",
    "Household settings (built-in Enea tariffs)": "Ustawienia gospodarstwa (wbudowane taryfy Enea)",
    "Defaults can be saved in config.ini, section [gospodarstwo].": "Wartosci domyslne mozna zapisac w config.ini, w sekcji [gospodarstwo].",
    "Number of phases of the connection (default: 1).": "Liczba faz przylacza (domyslnie: 1).",
    "Annual consumption in kWh; selects the capacity and transition fee bracket (default: above 2800).": "Roczne zuzycie w kWh; wyznacza prog oplaty mocowej i przejsciowej (domyslnie: powyzej 2800).",
    "Billing period in months; affects the subscription fee until 2026-09-30 (default: 1).": "Okres rozliczeniowy w miesiacach; wplywa na abonament do 30.09.2026 (domyslnie: 1).",
    "Price freeze kWh limit in 2023 and 2024 (default: podstawowy).": "Limit kWh mrozenia cen w 2023 i 2024 r. (domyslnie: podstawowy).",
    "obowiazujace: rates in force at the time of consumption (default); biezace: today's rates for the whole history, without price freeze.": "obowiazujace: stawki z czasu zuzycia (domyslnie); biezace: dzisiejsze stawki dla calej historii, bez mrozenia cen.",
}

po = polib.pofile("locales/pl/LC_MESSAGES/eanalizer.po")

print("Translating file: locales/pl/LC_MESSAGES/eanalizer.po")
untranslated = []
for entry in po:
    if not entry.msgstr and entry.msgid in translations:
        entry.msgstr = translations[entry.msgid]
        print(f"Translated: '{entry.msgid}' -> '{entry.msgstr}'")
    elif not entry.msgstr:
        untranslated.append(entry.msgid)

if untranslated:
    print("\nWarning: The following strings are not translated:")
    for msgid in untranslated:
        print(f"  - {msgid}")

po.save()
print("\nTranslation complete.")
