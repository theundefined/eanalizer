"""
Wbudowane taryfy Enea (sprzedaż Enea S.A. + dystrybucja Enea Operator) zmienne
w czasie, od 2021 r., z mrożeniem cen. Stawki netto: data/enea_tariffs.csv;
źródła, założenia i przybliżenia: docs/taryfy-enea.md.

Cenę każdej godziny ustala wyłącznie EneaTariffs.price_consumption. W latach
z limitem kWh (2023, I poł. 2024) zależy ona od zużycia od początku okresu
limitu, więc nie da się jej wyznaczyć z samej daty.
"""

import calendar
import csv
import math
from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import holidays

from .config import LEGACY_DEFAULT_TARIFFS
from .models import ConsumptionPricing
from .netmetering import settle_net_metering_zones
from .tariffs import TariffManager, count_months

DATA_FILE = Path(__file__).resolve().parent / "data" / "enea_tariffs.csv"

# Dopiero od 2024 r. ponad limitem obowiązuje niższa z cen: maksymalna albo
# taryfowa. W 2023 r. taryfa podaje ponad limitem wprost cenę maksymalną.
NIZSZA_CENA_PONAD_LIMITEM_OD = date(2024, 1, 1)
LIMIT_EPSILON_KWH = 1e-6
# Tyle brakujących godzin w okresie limitu nie wywołuje jeszcze ostrzeżenia.
MISSING_HOURS_TOLERANCE = 24


def _hours(in_first_zone, first_zone: str, second_zone: str) -> Tuple[str, ...]:
    return tuple(first_zone if in_first_zone(h) else second_zone for h in range(24))


_G11 = ("stala",) * 24
_G12 = _hours(lambda h: h < 6 or h >= 22 or 13 <= h < 15, "nocna", "dzienna")
# taryfa -> (strefy godzin w dni robocze, strefy w weekendy i święta)
ZONE_HOURS = {
    "G11": (_G11, _G11),
    "G12": (_G12, _G12),
    "G12w": (
        _hours(lambda h: 6 <= h < 21, "szczytowa", "pozaszczytowa"),
        ("pozaszczytowa",) * 24,
    ),
}


@dataclass(frozen=True)
class HouseholdSettings:
    """Ustawienia gospodarstwa domowego wpływające na stawki wbudowanych taryf."""

    fazy: int = 1
    roczne_zuzycie: Optional[float] = None  # None = powyżej 2800 kWh
    okres_rozliczeniowy: int = 1  # miesiące
    limit_mrozenia: str = "podstawowy"
    ceny: str = "obowiazujace"

    @classmethod
    def from_values(cls, values: Mapping[str, Any]) -> "HouseholdSettings":
        """Tworzy ustawienia z tekstów (config.ini, CLI); ValueError przy błędzie."""
        parsed: Dict[str, Any] = {}
        for name, value in values.items():
            if name == "roczne_zuzycie":
                try:
                    number = float(str(value).replace(",", "."))
                except ValueError:
                    number = math.nan
                if not (math.isfinite(number) and number >= 0):
                    raise ValueError(
                        f"roczne_zuzycie: '{value}' nie jest nieujemną liczbą kWh."
                    )
                parsed[name] = number
            elif name in SETTING_CHOICES:
                choices = {str(choice): choice for choice in SETTING_CHOICES[name]}
                if str(value).strip() not in choices:
                    raise ValueError(
                        f"{name}: niedozwolona wartość '{value}' "
                        f"(możliwe: {', '.join(choices)})."
                    )
                parsed[name] = choices[str(value).strip()]
            else:
                raise ValueError(
                    f"nieznane ustawienie '{name}' (możliwe: "
                    f"{', '.join(cls.__dataclass_fields__)})."
                )
        return cls(**parsed)

    @property
    def prog_mocowej(self) -> str:
        if self.roczne_zuzycie is None or self.roczne_zuzycie > 2800:
            return ">2800"
        if self.roczne_zuzycie > 1200:
            return ">1200-2800"
        return "500-1200" if self.roczne_zuzycie >= 500 else "<500"

    @property
    def prog_przejsciowej(self) -> str:
        prog = self.prog_mocowej
        return ">1200" if prog.startswith(">") else prog


SETTING_CHOICES = {
    "fazy": [1, 3],
    "okres_rozliczeniowy": [1, 2, 6, 12],
    "limit_mrozenia": ["podstawowy", "niepelnosprawnosc", "rolnik-kdr"],
    "ceny": ["obowiazujace", "biezace"],
}


@dataclass(frozen=True)
class Rate:
    """Wiersz pliku składników."""

    valid_from: date
    valid_to: date
    value: float
    excise_included: bool
    provisional: bool


@dataclass(frozen=True)
class RatePeriod:
    """Stawki brutto jednej taryfy w okresie, w którym żadna się nie zmienia."""

    start: date
    energy: Dict[str, float]  # strefa -> zł/kWh (przy limicie: ponad limitem)
    dist: Dict[str, float]
    fixed_fee: float  # zł/miesiąc
    price_cap: bool  # cena maksymalna bez limitu kWh
    provisional: bool
    # Tylko przy mrożeniu z limitem kWh:
    limit: Optional[float] = None
    limit_start: Optional[date] = None
    limit_end: Optional[date] = None
    frozen_energy: Optional[Dict[str, float]] = None
    frozen_dist: Optional[Dict[str, float]] = None
    frozen_fixed_fee: float = 0.0

    def blended(self, zone: str, share: float) -> Tuple[float, float]:
        """Ceny (energia, dystrybucja), gdy w limicie mieści się część `share`."""
        if self.limit is None or share <= 0:
            return self.energy[zone], self.dist[zone]
        if share >= 1:
            return self.frozen_energy[zone], self.frozen_dist[zone]
        return (
            share * self.frozen_energy[zone] + (1 - share) * self.energy[zone],
            share * self.frozen_dist[zone] + (1 - share) * self.dist[zone],
        )


class RateTable:
    """Składniki cen netto z pliku danych, wyszukiwane po dacie."""

    def __init__(self, path: Path = DATA_FILE):
        self._rates: Dict[Tuple[str, str, str, str], List[Rate]] = {}
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                key = (row["skladnik"], row["grupa"], row["strefa"], row["wariant"])
                self._rates.setdefault(key, []).append(
                    Rate(
                        valid_from=date.fromisoformat(row["valid_from"]),
                        valid_to=date.fromisoformat(row["valid_to"]),
                        value=float(row["wartosc_netto"]),
                        excise_included=row["akcyza_w_cenie"] == "1",
                        provisional=row["prowizoryczne"] == "1",
                    )
                )
        sales = [
            rate
            for key, rates in self._rates.items()
            if key[0] == "energia_taryfowa"
            for rate in rates
        ]
        self.first_day = min(rate.valid_from for rate in sales)
        self.last_day = max(rate.valid_to for rate in sales)

    def items(self):
        return self._rates.items()

    def change_days(self) -> List[date]:
        """Dni, od których może obowiązywać inna stawka."""
        days = {self.first_day}
        for rates in self._rates.values():
            for rate in rates:
                days.update((rate.valid_from, rate.valid_to + timedelta(days=1)))
        return sorted(d for d in days if self.first_day <= d <= self.last_day)

    def find(
        self, day: date, skladnik: str, grupa: str, strefa: str = "", wariant: str = ""
    ) -> Optional[Rate]:
        for group in (grupa, ""):
            for rate in self._rates.get((skladnik, group, strefa, wariant), []):
                if rate.valid_from <= day <= rate.valid_to:
                    return rate
        return None

    def get(self, day: date, *key: str) -> Rate:
        """Jak find, ale brak stawki jest błędem danych, a nie ceną 0."""
        rate = self.find(day, *key)
        if rate is None:
            raise ValueError(f"Brak stawki {' / '.join(filter(None, key))} na {day}.")
        return rate


class EneaTariffs:
    """Wycena według wbudowanych taryf Enea."""

    def __init__(
        self,
        years: range,
        settings: Optional[HouseholdSettings] = None,
        today: Optional[date] = None,
        rates: Optional[RateTable] = None,
    ):
        self.settings = settings or HouseholdSettings()
        self.today = today or date.today()
        self.rates = rates or RateTable()
        self.holidays = holidays.Poland(years=years)
        self._periods: Dict[Tuple[str, bool], List[RatePeriod]] = {}
        self._holiday_cache: Dict[date, bool] = {}

    # --- stawki ---

    def _build_period(self, tariff: str, day: date, prosument: bool) -> RatePeriod:
        def get(skladnik: str, strefa: str = "", wariant: str = "") -> Rate:
            return self.rates.get(day, skladnik, tariff, strefa, wariant)

        def find(skladnik: str, strefa: str = "", wariant: str = "") -> Optional[Rate]:
            return self.rates.find(day, skladnik, tariff, strefa, wariant)

        vat = 1 + get("vat").value / 100
        excise = get("akcyza").value

        def energy_price(rate: Rate) -> float:
            return (rate.value + (0.0 if rate.excise_included else excise)) * vat

        settings = self.settings
        limit = find("limit_zamrozenia", "", settings.limit_mrozenia)
        if settings.ceny == "biezace":
            limit = None
        surcharges = get("oze").value + get("kogeneracyjna").value
        phases = f"{settings.fazy}f"
        other_fees = [
            get("mocowa", "", settings.prog_mocowej),
            get("przejsciowa", "", settings.prog_przejsciowej),
            get("abonament_dystrybucja", "", str(settings.okres_rozliczeniowy)),
            get("abonament_sprzedaz", "", "prosument" if prosument else "nie-prosument"),
        ]
        fees = sum(fee.value for fee in other_fees)

        energy, dist = {}, {}
        price_cap = False
        provisional = any(fee.provisional for fee in other_fees)
        zones = sorted(set(ZONE_HOURS[tariff][0]))
        for zone in zones:
            tariff_rate = get("energia_taryfowa", zone)
            provisional = provisional or tariff_rate.provisional
            energy[zone] = energy_price(tariff_rate)
            if limit is not None:
                max_price = energy_price(get("energia_cena_maksymalna", zone, "ponad-limit"))
                if day >= NIZSZA_CENA_PONAD_LIMITEM_OD:
                    max_price = min(max_price, energy[zone])
                energy[zone] = max_price
            else:
                cap = find("energia_cena_maksymalna", zone, "bez-limitu")
                if cap is not None:
                    price_cap = True
                    energy[zone] = min(energy_price(cap), energy[zone])
            dist[zone] = (
                get("siec_zmienna", zone).value + get("jakosciowa").value + surcharges
            ) * vat

        period = RatePeriod(
            start=day,
            energy=energy,
            dist=dist,
            fixed_fee=(get("siec_stala", "", phases).value + fees) * vat,
            price_cap=price_cap,
            provisional=provisional,
        )
        if limit is None:
            return period
        frozen_quality = get("jakosciowa_zamrozona_w_limicie").value
        return replace(
            period,
            limit=limit.value,
            limit_start=limit.valid_from,
            limit_end=limit.valid_to,
            frozen_energy={
                zone: energy_price(get("energia_zamrozona_w_limicie", zone))
                for zone in zones
            },
            frozen_dist={
                zone: (
                    get("siec_zmienna_zamrozona_w_limicie", zone).value
                    + frozen_quality
                    + surcharges
                )
                * vat
                for zone in zones
            },
            frozen_fixed_fee=(
                get("siec_stala_zamrozona_w_limicie", "", phases).value + fees
            )
            * vat,
        )

    def _canonical(self, tariff: str) -> Optional[str]:
        return next((t for t in ZONE_HOURS if t.lower() == tariff.lower()), None)

    def periods(self, tariff: str, prosument: bool) -> List[RatePeriod]:
        """Kolejne okresy stałych stawek (przy cenach bieżących: jeden)."""
        key = (self._canonical(tariff), prosument)
        if key not in self._periods:
            if self.settings.ceny == "biezace":
                day = min(max(self.today, self.rates.first_day), self.rates.last_day)
                periods = [self._build_period(key[0], day, prosument)]
            else:
                periods = []
                for day in self.rates.change_days():
                    period = self._build_period(key[0], day, prosument)
                    if not periods or replace(period, start=periods[-1].start) != periods[-1]:
                        periods.append(period)
            self._periods[key] = periods
        return self._periods[key]

    def period_at(self, tariff: str, day: date, prosument: bool = False) -> RatePeriod:
        """Okres obejmujący dzień; poza zakresem danych najbliższy znany."""
        periods = self.periods(tariff, prosument)
        index = bisect_right([p.start for p in periods], day) - 1
        return periods[max(index, 0)]

    # --- interfejs wspólny z TariffManager ---

    def get_all_tariffs(self) -> List[str]:
        return list(ZONE_HOURS)

    def _day_zones(self, tariff: str, day: date) -> Tuple[str, ...]:
        day_off = self._holiday_cache.get(day)
        if day_off is None:
            day_off = day.weekday() >= 5 or day in self.holidays
            self._holiday_cache[day] = day_off
        return ZONE_HOURS[self._canonical(tariff)][1 if day_off else 0]

    def get_zone(self, timestamp: datetime, tariff: str) -> str:
        return self._day_zones(tariff, timestamp.date())[timestamp.hour]

    def get_most_expensive_zone(self, timestamp: datetime, tariff: str) -> str:
        period = self.period_at(tariff, timestamp.date())
        return max(period.energy, key=lambda z: period.energy[z] + period.dist[z])

    def get_limit_start(self, timestamp: datetime, tariff: str) -> Optional[datetime]:
        """Początek okresu limitu mrożenia obejmującego datę albo None."""
        start = self.period_at(tariff, timestamp.date()).limit_start
        return datetime(start.year, start.month, start.day) if start else None

    def price_consumption(
        self,
        tariff: str,
        timestamps: Sequence[datetime],
        pobor: Sequence[float],
        oddanie: Sequence[float],
        net_metering_ratio: Optional[float] = None,
        history: Sequence[Tuple[datetime, float]] = (),
        prosument: bool = False,
    ) -> ConsumptionPricing:
        """
        Wycenia pobór z sieci godzina po godzinie i liczy opłaty stałe.

        history: wcześniejszy pobór (czas, kWh) z okresu limitu, w którym
        zaczynają się dane - tylko zużywa limit, nie jest wyceniany.
        Przy net-meteringu limit zużywa energia po opuście, znana dopiero po
        rozliczeniu całego okresu. Godziny dostają wtedy cenę mieszaną według
        udziału energii mieszczącej się w limicie, a historia nie jest używana.
        """
        days = [ts.date() for ts in timestamps]
        hour_periods: List[RatePeriod] = []
        zones: List[str] = []
        current_day = None
        for ts, day in zip(timestamps, days):
            if day != current_day:
                current_day = day
                period = self.period_at(tariff, day, prosument)
                day_zones = self._day_zones(tariff, day)
            hour_periods.append(period)
            zones.append(day_zones[ts.hour])

        net_metering = net_metering_ratio is not None
        shares: Dict[date, float] = {}
        exhausted_on: Dict[date, date] = {}
        usage: Dict[date, Dict[str, float]] = {}
        notes: List[str] = []
        if net_metering:
            shares, usage = self._net_metering_shares(
                days, hour_periods, zones, pobor, oddanie, net_metering_ratio
            )
            prices = [
                period.blended(zone, shares.get(period.limit_start, 1.0))
                for period, zone in zip(hour_periods, zones)
            ]
        else:
            prices, usage, exhausted_on = self._price_with_counter(
                timestamps, hour_periods, zones, pobor, history
            )
            notes += self._missing_history_notes(timestamps, hour_periods, history)

        return ConsumptionPricing(
            zones=zones,
            energy_prices=[price[0] for price in prices],
            dist_prices=[price[1] for price in prices],
            fixed_fee=self._fixed_fees(
                tariff, days[0], days[-1], prosument, shares, exhausted_on
            ),
            average_zone_prices=True,
            periods=self._describe_periods(days, hour_periods, usage, net_metering),
            notes=self._range_notes(days, hour_periods) + notes,
        )

    # --- mrożenie cen ---

    @staticmethod
    def _price_with_counter(timestamps, hour_periods, zones, pobor, history):
        """Ceny godzin według licznika kWh zerowanego na początku okresu limitu."""
        prices: List[Tuple[float, float]] = []
        usage: Dict[date, Dict[str, float]] = {}
        exhausted_on: Dict[date, date] = {}
        counter = 0.0
        limit_start = None
        for ts, period, zone, kwh in zip(timestamps, hour_periods, zones, pobor):
            if period.limit is None:
                prices.append((period.energy[zone], period.dist[zone]))
                continue
            if period.limit_start != limit_start:
                limit_start = period.limit_start
                counter = 0.0
                for earlier_ts, earlier_kwh in history:
                    if limit_start <= earlier_ts.date() <= period.limit_end:
                        counter += earlier_kwh
                        if counter >= period.limit - LIMIT_EPSILON_KWH:
                            exhausted_on.setdefault(limit_start, earlier_ts.date())
                used = usage[limit_start] = {
                    "limit": period.limit,
                    "wczesniej": counter,
                    "w_limicie": 0.0,
                    "ponad_limit": 0.0,
                }
            left = period.limit - counter
            if left <= LIMIT_EPSILON_KWH:
                left = 0.0
            within = min(kwh, left)
            counter += kwh
            used["w_limicie"] += within
            used["ponad_limit"] += kwh - within
            if kwh > 0:
                share = within / kwh
            else:  # cena krańcowa: tyle kosztowałaby następna kWh
                share = 1.0 if left > 0 else 0.0
            prices.append(period.blended(zone, share))
            if counter >= period.limit - LIMIT_EPSILON_KWH:
                exhausted_on.setdefault(limit_start, ts.date())
        return prices, usage, exhausted_on

    @staticmethod
    def _net_metering_shares(days, hour_periods, zones, pobor, oddanie, ratio):
        """
        Przybliżenie: udział energii po opuście, który mieści się w limicie.
        Energię do opłacenia w strefie dzieli się między okresy limitu
        proporcjonalnie do poboru, a limit - proporcjonalnie do miesięcy okresu
        limitu objętych analizą.
        """
        zone_import: Dict[str, float] = {}
        zone_export: Dict[str, float] = {}
        by_period: Dict[str, Dict[int, List[float]]] = {}
        limits: Dict[date, RatePeriod] = {}
        periods = {}
        for period, zone, kwh_in, kwh_out in zip(hour_periods, zones, pobor, oddanie):
            zone_import[zone] = zone_import.get(zone, 0.0) + kwh_in
            zone_export[zone] = zone_export.get(zone, 0.0) + kwh_out
            periods[id(period)] = period
            sums = by_period.setdefault(zone, {}).setdefault(id(period), [0.0, 0])
            sums[0] += kwh_in
            sums[1] += 1
            if period.limit is not None:
                limits[period.limit_start] = period
        if not limits:
            return {}, {}

        def average_price(zone: str) -> float:
            # Bez poboru w strefie wagą jest liczba godzin.
            weight = 0 if zone_import[zone] > 0 else 1
            sums = by_period[zone]
            cost = sum(
                sums[key][weight]
                * sum(periods[key].blended(zone, shares.get(periods[key].limit_start, 1.0)))
                for key in sums
            )
            return cost / sum(s[weight] for s in sums.values())

        shares = {start: 1.0 for start in limits}
        usage: Dict[date, Dict[str, float]] = {}
        order: List[str] = []
        # Kolejność stref zależy od cen, a ceny od udziałów; zwykle jeden obieg.
        for _ in range(len(zone_import) + 2):
            new_order = sorted(zone_import, key=average_price, reverse=True)
            if new_order == order:
                break
            order = new_order
            settled = settle_net_metering_zones(order, zone_import, zone_export, ratio)
            for start, period in limits.items():
                payable = sum(
                    settled[zone]["energia_do_oplacenia"]
                    * sum(
                        sums[0]
                        for key, sums in by_period[zone].items()
                        if periods[key].limit_start == start
                    )
                    / zone_import[zone]
                    for zone in order
                    if zone_import[zone] > 0
                )
                covered = count_months(
                    max(days[0], start), min(days[-1], period.limit_end)
                )
                limit = period.limit * covered / count_months(start, period.limit_end)
                shares[start] = min(1.0, limit / payable) if payable > 0 else 1.0
                usage[start] = {
                    "limit": limit,
                    "wczesniej": 0.0,
                    "w_limicie": payable * shares[start],
                    "ponad_limit": payable * (1 - shares[start]),
                }
        return shares, usage

    def _fixed_fees(self, tariff, first, last, prosument, shares, exhausted_on):
        """
        Suma opłat stałych za wszystkie miesiące dotknięte analizą, w pełnej
        wysokości. Zmiana stawki w środku miesiąca: średnia ważona dniami.
        Zamrożona stawka sieciowa obowiązuje do dnia wyczerpania limitu włącznie
        (net-metering: w części równej udziałowi energii w limicie).
        """

        def daily_rate(day: date) -> float:
            period = self.period_at(tariff, day, prosument)
            if period.limit is None:
                return period.fixed_fee
            if period.limit_start in shares:
                share = shares[period.limit_start]
            else:
                share = float(day <= exhausted_on.get(period.limit_start, day))
            return share * period.frozen_fixed_fee + (1 - share) * period.fixed_fee

        total = 0.0
        for index in range(count_months(first, last)):
            year, month = divmod(first.year * 12 + first.month - 1 + index, 12)
            length = calendar.monthrange(year, month + 1)[1]
            total += (
                math.fsum(daily_rate(date(year, month + 1, d + 1)) for d in range(length))
                / length
            )
        return total

    # --- opis dla użytkownika ---

    def _describe_periods(self, days, hour_periods, usage, net_metering):
        """Okresy cenowe objęte analizą, sąsiednie o tym samym trybie połączone."""
        if self.settings.ceny == "biezace":
            mode = f"stawki z {self.today} dla całego okresu, bez mrożenia"
            return [{"od": days[0], "do": days[-1], "tryb": mode, "zmiany": []}]
        result: List[Dict[str, Any]] = []
        previous = None
        for day, period in zip(days, hour_periods):
            if period is not previous:
                if period.limit is not None:
                    mode = "mrożenie cen do limitu kWh"
                elif period.price_cap:
                    mode = "cena maksymalna energii"
                else:
                    mode = "ceny z taryfy"
                key = (mode, period.limit_start)
                if result and result[-1]["klucz"] == key:
                    result[-1]["zmiany"].append(period.start)
                else:
                    result.append({"klucz": key, "od": day, "tryb": mode, "zmiany": []})
                    if period.limit is not None:
                        result[-1]["limit"] = usage[period.limit_start]
                        result[-1]["po_opuscie"] = net_metering
                previous = period
            result[-1]["do"] = day
        for entry in result:
            del entry["klucz"]
        return result

    def _range_notes(self, days, hour_periods) -> List[str]:
        notes = []
        first, last = self.rates.first_day, self.rates.last_day
        if self.settings.ceny == "biezace":
            checked = [self.today]
        else:
            checked = [days[0], days[-1]]
        if checked[0] < first:
            notes.append(f"Brak stawek sprzed {first} - użyto najwcześniejszych znanych.")
        if checked[-1] > last:
            notes.append(f"Brak stawek po {last} - użyto ostatnich znanych.")
        provisional = next((p for p in hour_periods if p.provisional), None)
        if provisional is not None:
            notes.append(
                f"Ceny sprzedaży energii od {provisional.start.year}-01-01 są "
                "prowizoryczne (taryfa jeszcze niezatwierdzona, przyjęto "
                "poprzednią) - wynik może się zmienić."
            )
        return notes

    @staticmethod
    def _missing_history_notes(timestamps, hour_periods, history) -> List[str]:
        """Ostrzeżenia, gdy danych nie starcza do policzenia zużycia limitu."""
        known: Dict[date, List[datetime]] = {}
        periods: Dict[date, RatePeriod] = {}
        for ts, period in zip(timestamps, hour_periods):
            if period.limit_start is not None:
                if period.limit_start not in periods:
                    periods[period.limit_start] = period
                    known[period.limit_start] = [
                        earlier
                        for earlier, _ in history
                        if period.limit_start <= earlier.date() <= period.limit_end
                    ]
                known[period.limit_start].append(ts)
        notes = []
        for start, hours in known.items():
            begin = datetime(start.year, start.month, start.day)
            expected = (hours[-1] - begin).total_seconds() / 3600 + 1
            missing = int(expected) - len(hours)
            if missing > MISSING_HOURS_TOLERANCE:
                notes.append(
                    f"Limit mrożenia od {start}: w danych brakuje {missing} "
                    f"godzin (pierwsza znana: {hours[0]:%Y-%m-%d}). Zużycie z "
                    "tych godzin nie pomniejszyło limitu, więc koszt może być "
                    "zaniżony."
                )
        return notes


class HouseholdTariffs:
    """
    Taryfy użytkownika z pliku tariffs.csv (stałe ceny), a pozostałe - wbudowane.
    Plik nadpisuje wbudowane taryfy osobno dla każdej nazwy taryfy.
    """

    def __init__(
        self,
        tariffs_file: Path,
        years: range,
        settings: Optional[HouseholdSettings] = None,
        today: Optional[date] = None,
    ):
        self.tariffs_file = tariffs_file
        self.builtin = EneaTariffs(years, settings, today)
        self.user: Optional[TariffManager] = None
        self.user_tariffs: List[str] = []
        self.file_ignored = False
        if not Path(tariffs_file).is_file():
            return
        user = TariffManager(str(tariffs_file), years)
        columns = set(user.tariffs_df.columns)
        if "price_per_kwh" in columns and "energy_price" not in columns:
            self.file_ignored = True  # format sprzed 0.2, nieobsługiwany od dawna
            return
        missing = [c for c in _tariff_columns() if c not in columns]
        if missing:
            raise ValueError(
                f"Plik taryf {tariffs_file}: brak kolumn {', '.join(missing)}."
            )
        self.user = user
        self.user_tariffs = [
            tariff
            for tariff in user.get_all_tariffs()
            if not _is_legacy_default(user, tariff)
        ]

    def _source(self, tariff: str):
        if tariff.lower() in (t.lower() for t in self.user_tariffs):
            return self.user
        if self.builtin._canonical(tariff) is None:
            raise ValueError(f"Nieznana taryfa: {tariff}")
        return self.builtin

    def get_all_tariffs(self) -> List[str]:
        overridden = {t.lower() for t in self.user_tariffs}
        builtin = [
            t for t in self.builtin.get_all_tariffs() if t.lower() not in overridden
        ]
        return builtin + self.user_tariffs

    def get_zone(self, timestamp: datetime, tariff: str) -> Optional[str]:
        return self._source(tariff).get_zone(timestamp, tariff)

    def get_most_expensive_zone(
        self, timestamp: datetime, tariff: str
    ) -> Optional[str]:
        return self._source(tariff).get_most_expensive_zone(timestamp, tariff)

    def get_limit_start(self, timestamp: datetime, tariff: str) -> Optional[datetime]:
        return self._source(tariff).get_limit_start(timestamp, tariff)

    def price_consumption(self, tariff: str, *args, **kwargs) -> ConsumptionPricing:
        source = self._source(tariff)
        pricing = source.price_consumption(tariff, *args, **kwargs)
        if source is self.user:
            pricing.notes.append(
                f"Stałe ceny z pliku {self.tariffs_file} dla całego okresu."
            )
        return pricing


def _tariff_columns() -> List[str]:
    return LEGACY_DEFAULT_TARIFFS[0].split("\n", 1)[0].split(",")


def _rule_key(row: Mapping[str, Any]) -> Tuple:
    return (
        str(row["tariff"]).lower(),
        row["zone_name"],
        row["day_type"],
        int(row["start_hour"]),
        int(row["end_hour"]),
        *(round(float(row[c]), 9) for c in ("energy_price", "dist_price", "dist_fee")),
    )


def _is_legacy_default(user: TariffManager, tariff: str) -> bool:
    """
    Czy wiersze taryfy są takie same jak w pliku tworzonym przez starsze wersje
    programu? Wtedy nie jest to zmiana użytkownika i lepsze są stawki wbudowane.
    """

    def rules(rows) -> set:
        return {_rule_key(r) for r in rows if str(r["tariff"]).lower() == tariff.lower()}

    try:
        user_rules = rules(user.tariffs_df.to_dict("records"))
    except ValueError as e:
        raise ValueError(f"Plik taryf: błędna liczba w taryfie {tariff} ({e}).")
    return any(
        user_rules == rules(csv.DictReader(content.splitlines()))
        for content in LEGACY_DEFAULT_TARIFFS
    )


def print_price_info(pricing_by_tariff: Mapping[str, Mapping[str, Any]]):
    """
    Wypisuje okresy cenowe i uwagi. Klucze: nazwy taryf, wartości: podsumowania
    z run_full_analysis. Taryfy o takim samym opisie są łączone.
    """
    groups: Dict[str, Dict[str, Any]] = {}
    for tariff, summary in pricing_by_tariff.items():
        periods = summary.get("okresy_cen", [])
        notes = summary.get("uwagi_cen", [])
        if not periods and not notes:
            continue
        # Dni zmian stawek mogą się różnić (np. G11 pod ceną maksymalną nie
        # odczuwa zmiany taryfy) - to za mało, by powtarzać cały opis.
        description = "\n".join([_format_period(p, []) for p in periods] + notes)
        group = groups.setdefault(
            description,
            {
                "tariffs": [],
                "periods": periods,
                "notes": notes,
                "changes": [set() for _ in periods],
            },
        )
        group["tariffs"].append(tariff)
        for changes, period in zip(group["changes"], periods):
            changes.update(period["zmiany"])
    for group in groups.values():
        print(f"\n--- Ceny: {', '.join(group['tariffs'])} ---")
        for period, changes in zip(group["periods"], group["changes"]):
            print(_format_period(period, sorted(changes)))
        for note in group["notes"]:
            print(f"Uwaga: {note}")


def _format_period(period: Mapping[str, Any], changes: List[date]) -> str:
    text = f"{period['od']} - {period['do']}: {period['tryb']}"
    if changes:
        text += f" (zmiany stawek: {', '.join(map(str, changes))})"
    limit = period.get("limit")
    if limit is not None:
        kind = ", energia po opuście, w przybliżeniu" if period["po_opuscie"] else ""
        text += (
            f"\n  limit {limit['limit']:.0f} kWh{kind}: w limicie "
            f"{limit['w_limicie']:.1f} kWh, ponad limit {limit['ponad_limit']:.1f} kWh"
        )
        if limit["wczesniej"] > 0:
            text += f" (przed analizowanym okresem zużyto {limit['wczesniej']:.1f} kWh)"
    return text
