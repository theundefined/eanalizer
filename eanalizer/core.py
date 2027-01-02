from itertools import chain
from typing import List, Optional, Dict, Tuple, Any, Union
from datetime import datetime, date, timedelta
from .enea_tariffs import HouseholdTariffs, print_price_info
from .models import EnergyData, SimulationResult
from .tariffs import TariffManager
from .netbilling import print_net_billing_summary, settle_net_billing
from .netmetering import settle_net_metering_zones
import pandas as pd


def _simulate_storage(
    data: List[EnergyData], capacity: float, storage_efficiency: float
) -> List[SimulationResult]:
    """Bilansowanie godzinowe i magazyn fizyczny (pusty na początku), bez cen."""
    stan_magazynu = 0.0
    wyniki_symulacji = []

    # Hourly simulation
    for rekord in data:
        pobor_z_magazynu, oddanie_do_magazynu, pobor_z_sieci, oddanie_do_sieci = (
            0.0,
            0.0,
            0.0,
            0.0,
        )

        # Bilansowanie godzinowe
        if rekord.oddanie_przed > rekord.pobor_przed:
            nadwyzka = rekord.oddanie_przed - rekord.pobor_przed

            # Apply efficiency on charging
            wolne_miejsce_netto = capacity - stan_magazynu
            potrzebna_nadwyzka_brutto = (
                wolne_miejsce_netto / storage_efficiency
                if storage_efficiency > 0
                else float("inf")
            )

            realna_nadwyzka_do_ladowania = min(nadwyzka, potrzebna_nadwyzka_brutto)
            przyrost_stanu_magazynu = realna_nadwyzka_do_ladowania * storage_efficiency

            stan_magazynu += przyrost_stanu_magazynu
            oddanie_do_magazynu = realna_nadwyzka_do_ladowania
            oddanie_do_sieci = nadwyzka - oddanie_do_magazynu

            pobor_z_magazynu = 0.0
            pobor_z_sieci = 0.0

        elif rekord.pobor_przed > rekord.oddanie_przed:
            niedobor = rekord.pobor_przed - rekord.oddanie_przed

            # Discharging is 1:1
            pobor_z_magazynu = min(niedobor, stan_magazynu)
            stan_magazynu -= pobor_z_magazynu

            oddanie_do_magazynu = 0.0
            oddanie_do_sieci = 0.0
            pobor_z_sieci = niedobor - pobor_z_magazynu

        else:  # ideal self-consumption
            pobor_z_sieci = 0.0
            oddanie_do_sieci = 0.0
            pobor_z_magazynu = 0.0
            oddanie_do_magazynu = 0.0

        wyniki_symulacji.append(
            SimulationResult(
                timestamp=rekord.timestamp,
                pobor_z_sieci=pobor_z_sieci,
                oddanie_do_sieci=oddanie_do_sieci,
                pobor_z_magazynu=pobor_z_magazynu,
                oddanie_do_magazynu=oddanie_do_magazynu,
                stan_magazynu=stan_magazynu,
            )
        )
    return wyniki_symulacji


def run_full_analysis(
    data: List[EnergyData],
    capacity: float,
    tariff_manager: Union[TariffManager, HouseholdTariffs],
    tariff: str,
    net_metering_ratio: Optional[float] = None,
    storage_efficiency: float = 1.0,
    history: Optional[List[EnergyData]] = None,
) -> Tuple[Dict[str, Any], Optional[pd.DataFrame]]:
    """
    Runs a universal analysis, simulating a physical storage of a given
    capacity with a given efficiency.
    A capacity of 0 means a standard analysis without storage.
    Efficiency is applied during charging.
    history: records preceding `data`; they only use up the price-freeze kWh
    limit of the year in which `data` starts.
    Returns a summary dictionary and an optional DataFrame with hourly results.
    """
    if not data:
        return {}, None

    history = history or []
    wyniki_symulacji = _simulate_storage(data, capacity, storage_efficiency)
    limit_start = tariff_manager.get_limit_start(data[0].timestamp, tariff)
    earlier = []
    if limit_start is not None and net_metering_ratio is None:
        earlier = _simulate_storage(
            [d for d in history if limit_start <= d.timestamp < data[0].timestamp],
            capacity,
            storage_efficiency,
        )
    pricing = tariff_manager.price_consumption(
        tariff,
        [w.timestamp for w in wyniki_symulacji],
        [w.pobor_z_sieci for w in wyniki_symulacji],
        [w.oddanie_do_sieci for w in wyniki_symulacji],
        net_metering_ratio=net_metering_ratio,
        history=[(w.timestamp, w.pobor_z_sieci) for w in earlier],
        prosument=any(d.oddanie_przed > 0 for d in chain(data, history)),
    )

    stats: Dict[str, Any] = {"strefy": {}}
    price_sums: Dict[str, List[float]] = {}
    for wynik, zone, energy_price, dist_price in zip(
        wyniki_symulacji, pricing.zones, pricing.energy_prices, pricing.dist_prices
    ):
        wynik.energy_price = energy_price
        wynik.dist_price = dist_price
        if zone:
            price = energy_price + dist_price
            if zone not in stats["strefy"]:
                stats["strefy"][zone] = {
                    "pobor_z_sieci": 0,
                    "oddanie_do_sieci": 0,
                    "koszt_poboru": 0,
                    "price": price,
                }
                price_sums[zone] = [0.0, 0]
            zone_stats = stats["strefy"][zone]
            zone_stats["pobor_z_sieci"] += wynik.pobor_z_sieci
            zone_stats["oddanie_do_sieci"] += wynik.oddanie_do_sieci
            zone_stats["koszt_poboru"] += wynik.pobor_z_sieci * price
            price_sums[zone][0] += price
            price_sums[zone][1] += 1
    if pricing.average_zone_prices:
        for zone, zone_stats in stats["strefy"].items():
            if zone_stats["pobor_z_sieci"] > 0:
                zone_stats["price"] = (
                    zone_stats["koszt_poboru"] / zone_stats["pobor_z_sieci"]
                )
            else:
                zone_stats["price"] = price_sums[zone][0] / price_sums[zone][1]

    # Cost calculation based on aggregated zone data
    if net_metering_ratio is not None:
        total_cost = 0.0
        rollover_credit = 0.0
        strefy = stats["strefy"]
        sorted_zones = sorted(strefy, key=lambda z: strefy[z]["price"], reverse=True)
        settled = settle_net_metering_zones(
            sorted_zones,
            {zone: strefy[zone]["pobor_z_sieci"] for zone in strefy},
            {zone: strefy[zone]["oddanie_do_sieci"] for zone in strefy},
            net_metering_ratio,
        )
        for zone in sorted_zones:
            rollover_credit = settled[zone].pop("kredyt_koncowy")
            strefy[zone].update(settled[zone])
            koszt_strefy = strefy[zone]["energia_do_oplacenia"] * strefy[zone]["price"]
            strefy[zone]["koszt_poboru"] = koszt_strefy
            total_cost += koszt_strefy

        stats["calkowity_koszt"] = total_cost
        stats["niewykorzystany_kredyt_koncowy"] = rollover_credit
    else:
        stats["calkowity_koszt"] = sum(
            zone_stats["koszt_poboru"] for zone_stats in stats["strefy"].values()
        )

    stats["oplaty_stale"] = pricing.fixed_fee
    stats["calkowity_koszt"] += pricing.fixed_fee
    stats["okresy_cen"] = pricing.periods
    stats["uwagi_cen"] = pricing.notes

    oryginalny_pobor = sum(d.pobor_przed for d in data)
    calkowity_pobor_z_sieci = sum(
        zone_stats["pobor_z_sieci"] for zone_stats in stats["strefy"].values()
    )
    # "oszczednosc" obejmuje też autokonsumpcję z samego bilansowania godzinowego;
    # to, co faktycznie dał magazyn, to energia z niego pobrana.
    stats["oszczednosc"] = oryginalny_pobor - calkowity_pobor_z_sieci
    stats["pobor_z_magazynu"] = sum(w.pobor_z_magazynu for w in wyniki_symulacji)

    return stats, pd.DataFrame([vars(w) for w in wyniki_symulacji])


def print_analysis_summary(
    summary: Dict[str, Any],
    capacity: float,
    tariff: str,
    net_metering_ratio: Optional[float],
):
    """Prints a formatted summary of the analysis results."""
    header = "--- Analiza zużycia i kosztów ---"
    if capacity > 0:
        header = f"--- Wyniki symulacji magazynu fizycznego ({capacity} kWh) dla taryfy {tariff.upper()} ---"
    print(f"\n{header}")

    for zone, stats in sorted(summary.get("strefy", {}).items()):
        print(
            f"\n--- STREFA: {zone.upper()} (cena: {stats.get('price', 0):.2f} zł/kWh) ---"
        )
        pobor_z_sieci = stats.get("pobor_z_sieci", 0)
        oddanie_do_sieci = stats.get("oddanie_do_sieci", 0)

        # In case of capacity=0, these are just the balanced values
        if capacity > 0:
            print(f"Energia pobrana z sieci: {pobor_z_sieci:.3f} kWh")
            print(f"Energia oddana do sieci:  {oddanie_do_sieci:.3f} kWh")
        else:
            print(f"Energia pobrana (po bilansowaniu): {pobor_z_sieci:.3f} kWh")
            print(f"Energia oddana (po bilansowaniu):  {oddanie_do_sieci:.3f} kWh")

        if net_metering_ratio is not None:
            print(
                f"Wytworzony kredyt w strefie ({int(net_metering_ratio * 100)}%): {stats.get('magazyn_w_strefie', 0):.3f} kWh"
            )
            print(
                f"Kredyt z poprzedniej strefy: {stats.get('kredyt_z_poprzedniej', 0):.3f} kWh"
            )
            print(
                f"Energia do opłacenia w strefie: {stats.get('energia_do_oplacenia', 0):.3f} kWh (koszt: {stats.get('koszt_poboru', 0):.2f} zł)"
            )
        else:
            print(f"Koszt energii pobranej: {stats.get('koszt_poboru', 0):.2f} zł")

    print("\n---------------------------------------------")
    print(f"OPLATY STALE: {summary.get('oplaty_stale', 0):.2f} zł")
    koszt_label = (
        "SUMARYCZNY KOSZT (z magazynem)"
        if capacity > 0
        else "SUMARYCZNY KOSZT (po rozliczeniu)"
    )
    print(f"{koszt_label}: {summary.get('calkowity_koszt', 0):.2f} zł")

    if net_metering_ratio is not None:
        print(
            f"Niewykorzystany kredyt na koniec okresu: {summary.get('niewykorzystany_kredyt_koncowy', 0):.3f} kWh"
        )
    if capacity > 0:
        print(
            f"Zaoszczedzona energia dzieki magazynowi: {summary.get('pobor_z_magazynu', 0):.3f} kWh"
        )
    print("---------------------------------------------")


def run_tariff_comparison(
    data: List[EnergyData],
    tariff_manager: TariffManager,
    capacity: float,
    net_metering_ratio: Optional[float],
    storage_efficiency: float,
    verbose: bool = False,
    net_billing: Optional[Dict[str, Any]] = None,
    history: Optional[List[EnergyData]] = None,
):
    """
    Calculates and prints the cost for all available tariffs, with or without
    a physical storage simulation.
    net_billing: optional dict with keys "rce_prices", "rcem_prices" and
    "wycena" - when given, costs are settled in the net-billing system.
    history: see run_full_analysis.
    """
    all_tariffs = tariff_manager.get_all_tariffs()
    results = {}
    breakdown = {}
    price_info = {}
    header = "--- Porównanie taryf ---"
    if capacity > 0:
        header = f"--- Porównanie taryf z magazynem fizycznym ({capacity} kWh, sprawność {int(storage_efficiency*100)}%) ---"
    print(f"\n{header}")

    if verbose:
        print(
            "Tryb szczegółowy włączony. Pokazywanie pełnej analizy dla każdej taryfy."
        )

    for tariff in all_tariffs:
        summary, simulation_df = run_full_analysis(
            data,
            capacity,
            tariff_manager,
            tariff,
            net_metering_ratio,
            storage_efficiency,
            history=history,
        )
        price_info[tariff] = summary
        if net_billing is not None:
            summary = settle_net_billing(
                simulation_df,
                tariff_manager,
                tariff,
                rce_prices=net_billing["rce_prices"],
                rcem_prices=net_billing["rcem_prices"],
                wycena=net_billing["wycena"],
                fixed_fee=summary.get("oplaty_stale", 0.0),
            )
            if verbose:
                print_net_billing_summary(summary, tariff, capacity)
        elif verbose:
            print_analysis_summary(summary, capacity, tariff, net_metering_ratio)

        cost = summary.get("calkowity_koszt")
        if cost is not None:
            oplaty_stale = summary.get("oplaty_stale", 0.0)
            results[tariff] = cost
            breakdown[tariff] = {
                "calkowity_koszt": cost,
                "koszt_energii": cost - oplaty_stale,
                "oplaty_stale": oplaty_stale,
            }

    print_price_info(price_info)

    sorted_results = sorted(results.items(), key=lambda item: item[1])

    if verbose:
        print(f"\n{'='*20} PODSUMOWANIE PORÓWNANIA {'='*20}")

    print(
        f"Analiza dla okresu od {data[0].timestamp.date()} do {data[-1].timestamp.date()}"
    )
    if net_metering_ratio:
        print(f"Uwzględniono net-metering ze współczynnikiem {net_metering_ratio}")
    if net_billing is not None:
        print(f"Uwzględniono net-billing (wycena: {net_billing['wycena'].upper()})")
    print("---------------------------------------------")
    for tariff, cost in sorted_results:
        b = breakdown[tariff]
        print(
            f"Taryfa {tariff:<5}: {b['calkowity_koszt']:>10.2f} zł "
            f"(energia: {b['koszt_energii']:>9.2f} zł, opłaty stałe: {b['oplaty_stale']:>8.2f} zł)"
        )
    print("---------------------------------------------")

    if sorted_results:
        best_tariff, best_cost = sorted_results[0]
        print(
            f"\nNajkorzystniejsza taryfa w tym okresie: {best_tariff} ({best_cost:.2f} zł)"
        )
    else:
        print("Nie udało się obliczyć kosztów dla żadnej taryfy.")
    return results


def run_rce_analysis(data: List[EnergyData], hourly_prices: Dict[datetime, float]):
    if not data or not hourly_prices:
        print("Brak danych lub cen RCE do przeprowadzenia analizy.")
        return
    total_cost, total_income = 0.0, 0.0
    for record in data:
        price = hourly_prices.get(record.timestamp)
        if price is not None and not pd.isna(price):
            total_cost += record.pobor * price
            total_income += record.oddanie * price
        else:
            print(f"Ostrzeżenie: Brak ceny RCE dla godziny {record.timestamp}.")
    print("\n--- Analiza finansowa (ceny RCE) ---")
    print(f"SUMARYCZNY KOSZT energii pobranej: {total_cost:.2f} zł")
    print(f"SUMARYCZNY PRZYCHÓD z energii oddanej: {total_income:.2f} zł")
    print(f"BILANS FINANSOWY (przychód - koszt): {total_income - total_cost:.2f} zł")
    print("----------------------------------------")


PREDEFINED_PERIODS = [
    "ostatnie-30-dni",
    "ostatnie-90-dni",
    "ostatnie-365-dni",
    "biezacy-miesiac",
    "poprzedni-miesiac",
    "biezacy-rok",
    "poprzedni-rok",
]


def resolve_predefined_period(
    data: List[EnergyData],
    okres: Optional[str] = None,
    ostatnie_dni: Optional[int] = None,
) -> Tuple[str, str]:
    """
    Wyznacza (data_start, data_koniec) w formacie RRRR-MM-DD dla predefiniowanego
    okresu. Punktem odniesienia jest data ostatniego dostępnego rekordu w danych
    (a nie dzisiejsza data), więc np. "ostatnie 365 dni" liczone są wstecz od
    momentu, do którego faktycznie sięgają dane.

    Jeśli wyliczony początek okresu wypada wcześniej niż najstarszy dostępny
    rekord w danych, zostaje przycięty do tej najstarszej daty — inaczej np.
    "ostatnie 365 dni" przy krótszej historii danych zgłaszałoby tysiące
    pozornie "brakujących" godzin sprzed zakresu, jaki użytkownik w ogóle ma.
    """
    if not data:
        raise ValueError("Brak danych do wyznaczenia okresu.")
    end_ref = max(d.timestamp for d in data).date()
    earliest = min(d.timestamp for d in data).date()

    def _clamp(start: date) -> str:
        return max(start, earliest).isoformat()

    if ostatnie_dni is not None:
        start = end_ref - timedelta(days=ostatnie_dni - 1)
        return _clamp(start), end_ref.isoformat()

    if okres == "ostatnie-30-dni":
        start = end_ref - timedelta(days=29)
        return _clamp(start), end_ref.isoformat()
    if okres == "ostatnie-90-dni":
        start = end_ref - timedelta(days=89)
        return _clamp(start), end_ref.isoformat()
    if okres == "ostatnie-365-dni":
        start = end_ref - timedelta(days=364)
        return _clamp(start), end_ref.isoformat()
    if okres == "biezacy-miesiac":
        start = end_ref.replace(day=1)
        return _clamp(start), end_ref.isoformat()
    if okres == "poprzedni-miesiac":
        first_of_current = end_ref.replace(day=1)
        last_of_previous = first_of_current - timedelta(days=1)
        first_of_previous = last_of_previous.replace(day=1)
        return _clamp(first_of_previous), last_of_previous.isoformat()
    if okres == "biezacy-rok":
        start = end_ref.replace(month=1, day=1)
        return _clamp(start), end_ref.isoformat()
    if okres == "poprzedni-rok":
        start = date(end_ref.year - 1, 1, 1)
        end = date(end_ref.year - 1, 12, 31)
        return _clamp(start), end.isoformat()

    raise ValueError(f"Nieznany okres: {okres}")


def filter_data_by_date(
    data: List[EnergyData], start_date_str: Optional[str], end_date_str: Optional[str]
) -> List[EnergyData]:
    if not data or not (start_date_str or end_date_str):
        return data
    try:
        start_date = (
            datetime.strptime(start_date_str, "%Y-%m-%d") if start_date_str else None
        )
        end_date = (
            datetime.strptime(end_date_str, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59
            )
            if end_date_str
            else None
        )
    except ValueError:
        print("Błąd: Niepoprawny format daty. Użyj formatu RRRR-MM-DD.")
        return []
    if start_date and end_date and start_date > end_date:
        print("Błąd: Data początkowa nie może być późniejsza niż data końcowa.")
        return []
    print(
        f"\nFiltrowanie danych w zakresie od {start_date_str or 'początku'} do {end_date_str or 'końca'}..."
    )
    filtered_list = [
        d
        for d in data
        if (not start_date or d.timestamp >= start_date)
        and (not end_date or d.timestamp <= end_date)
    ]
    print(f"Po filtrowaniu pozostało {len(filtered_list)} rekordów.")
    return filtered_list


def aggregate_daily_data(data: List[EnergyData]) -> pd.DataFrame:
    if not data:
        return pd.DataFrame()
    df = pd.DataFrame(data)
    df["date"] = df["timestamp"].dt.date
    daily_df = (
        df.groupby("date")
        .agg(
            pobor_przed=("pobor_przed", "sum"),
            oddanie_przed=("oddanie_przed", "sum"),
            pobor=("pobor", "sum"),
            oddanie=("oddanie", "sum"),
        )
        .reset_index()
    )
    return daily_df


def aggregate_monthly_data(data: List[EnergyData]) -> pd.DataFrame:
    if not data:
        return pd.DataFrame()
    df = pd.DataFrame(data)
    df["miesiac"] = df["timestamp"].dt.strftime("%Y-%m")
    monthly_df = (
        df.groupby("miesiac")
        .agg(
            pobor_przed=("pobor_przed", "sum"),
            oddanie_przed=("oddanie_przed", "sum"),
            pobor=("pobor", "sum"),
            oddanie=("oddanie", "sum"),
        )
        .reset_index()
        .sort_values("miesiac")
    )
    return monthly_df


def print_monthly_summary(monthly_df: pd.DataFrame):
    """Prints a table with monthly aggregated energy volumes."""
    if monthly_df.empty:
        return

    def _fmt(value: float) -> str:
        return f"{value:.3f} kWh"

    def _row(label: str, pobor_przed, oddanie_przed, pobor, oddanie) -> str:
        return (
            f"{label:<9} | {_fmt(pobor_przed):>12} | {_fmt(oddanie_przed):>12} | "
            f"{_fmt(pobor):>18} | {_fmt(oddanie):>18}"
        )

    print("\n--- Podsumowanie miesięczne ---")
    header = (
        f"{'Miesiąc':<9} | {'Pobrane':>12} | {'Wysłane':>12} | "
        f"{'Pobrane (bilans.)':>18} | {'Wysłane (bilans.)':>18}"
    )
    print(header)
    print("-" * len(header))
    for row in monthly_df.itertuples():
        print(
            _row(
                row.miesiac,
                row.pobor_przed,
                row.oddanie_przed,
                row.pobor,
                row.oddanie,
            )
        )
    print("-" * len(header))
    print(
        _row(
            "RAZEM",
            monthly_df["pobor_przed"].sum(),
            monthly_df["oddanie_przed"].sum(),
            monthly_df["pobor"].sum(),
            monthly_df["oddanie"].sum(),
        )
    )
    print("-" * len(header))


def export_to_csv(df: pd.DataFrame, file_path: str):
    if df.empty:
        print("Brak danych do wyeksportowania.")
        return
    price_columns = [c for c in ("energy_price", "dist_price") if c in df.columns]
    if price_columns:  # 3 miejsca po przecinku to za mało dla cen zł/kWh
        df = df.assign(
            **{
                column: [f"{price:.6f}".replace(".", ",") for price in df[column]]
                for column in price_columns
            }
        )
    try:
        df.to_csv(file_path, index=False, decimal=",", sep=";", float_format="%.3f")
        print(f"\nPomyślnie wyeksportowano dane do pliku: {file_path}")
    except Exception as e:
        print(f"\nBłąd podczas eksportowania pliku CSV: {e}")


def calculate_optimal_capacity(
    hourly_data: List[EnergyData],
    daily_data: pd.DataFrame,
    tariff_manager: TariffManager,
    tariff: str,
):
    if daily_data.empty or not hourly_data:
        return
    hourly_df = pd.DataFrame(hourly_data)
    hourly_df["date"] = hourly_df["timestamp"].dt.date
    net_export_days = daily_data[daily_data["oddanie"] > daily_data["pobor"]]
    capacity_for_export_days = 0
    if not net_export_days.empty:
        required_capacities = [
            hourly_df[hourly_df["date"] == day]["pobor"].sum()
            for day in net_export_days["date"]
        ]
        capacity_for_export_days = (
            max(required_capacities) if required_capacities else 0
        )
    capacity_for_import_days = 0

    # Most expensive zone of the tariff; with built-in tariffs prices depend on the date
    expensive_zones = [
        tariff_manager.get_most_expensive_zone(first_of_day, tariff)
        for first_of_day in hourly_df.groupby("date")["timestamp"].first()
    ]
    zone_by_day = dict(zip(sorted(hourly_df["date"].unique()), expensive_zones))
    if any(expensive_zones):
        in_expensive_zone = [
            tariff_manager.get_zone(ts, tariff) == zone_by_day[day]
            for ts, day in zip(hourly_df["timestamp"], hourly_df["date"])
        ]
        # Arbitrage capacity is the max consumption in the high zone on any given day
        pobor_w_strefie_wysokiej = (
            hourly_df[in_expensive_zone].groupby("date")["pobor_przed"].sum()
        )
        capacity_for_import_days = (
            pobor_w_strefie_wysokiej.max() if not pobor_w_strefie_wysokiej.empty else 0
        )
    optimal_capacity = max(capacity_for_export_days, capacity_for_import_days)
    print("\n--- Kalkulacja optymalnej pojemności magazynu ---")
    print(
        f"Pojemność wymagana dla dni z nadprodukcją: {capacity_for_export_days:.3f} kWh"
    )
    print(
        f"Pojemność wymagana dla arbitrażu taryfowego: {capacity_for_import_days:.3f} kWh"
    )
    print("Optymalna pojemność (większa z powyższych):")
    print(f"Wynik: {optimal_capacity:.3f} kWh")
    print("--------------------------------------------------")


def analyze_daily_trends(daily_df: pd.DataFrame):
    if daily_df.empty:
        return
    net_export_days_df = daily_df[daily_df["oddanie"] > daily_df["pobor"]]
    net_export_days_count = len(net_export_days_df)
    total_days = len(daily_df)
    percentage = (net_export_days_count / total_days) * 100 if total_days > 0 else 0
    print("\n--- Analiza trendów dziennych ---")
    print(
        f"Liczba dni z nadprodukcją energii: {net_export_days_count} z {total_days} dni"
    )
    print(f"Procent dni z nadprodukcją energii: {percentage:.2f}%")
    print("-----------------------------------")


def _is_probable_dst_spring_gap(ts: pd.Timestamp) -> bool:
    """
    Sprawdza, czy dana godzina przypada na ostatnią niedzielę marca (zmiana czasu
    na letni w Polsce), kiedy to jedna godzina zegarowa fizycznie nie istnieje.
    Dane od Enei zwykle mają w tym dniu jeden brakujący rekord godzinowy, co jest
    oczekiwane, a nie błędem w danych.
    """
    last_day_of_march = pd.Timestamp(year=ts.year, month=3, day=31)
    last_sunday = last_day_of_march - pd.Timedelta(
        days=(last_day_of_march.weekday() - 6) % 7
    )
    return ts.date() == last_sunday.date()


def find_missing_hours(
    data: List[EnergyData], start_date_str: Optional[str], end_date_str: Optional[str]
):
    if not data or not (start_date_str or end_date_str):
        return
    df = pd.DataFrame(data).set_index("timestamp")
    start_time = pd.to_datetime(start_date_str) if start_date_str else df.index.min()
    end_time = (
        pd.to_datetime(end_date_str).replace(hour=23, minute=59)
        if end_date_str
        else df.index.max()
    )
    expected_range = pd.date_range(start=start_time, end=end_time, freq="h")
    missing_timestamps = expected_range.difference(df.index)
    if not missing_timestamps.empty:
        print("\n--- UWAGA: Wykryto brakujące godziny w danych ---")
        if len(missing_timestamps) > 24:
            print(
                f"Wykryto {len(missing_timestamps)} brakujących godzin. Wyświetlanie może być skrócone."
            )
        for ts in missing_timestamps[:24]:
            note = (
                " (prawdopodobnie zmiana czasu na letni, a nie błąd w danych)"
                if _is_probable_dst_spring_gap(ts)
                else ""
            )
            print(f"Brak danych dla godziny: {ts.strftime('%Y-%m-%d %H:%M')}{note}")
        if len(missing_timestamps) > 24:
            print("...")
        print("-------------------------------------------------")
