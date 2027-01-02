import pandas as pd
import holidays
from datetime import datetime
from typing import Dict, List, Optional, Sequence, Tuple

from .models import ConsumptionPricing


def count_months(first: datetime, last: datetime) -> int:
    """Liczba miesięcy kalendarzowych, których dotyka okres."""
    return (last.year - first.year) * 12 + (last.month - first.month) + 1


class TariffManager:
    """Taryfy ze stałymi cenami z pliku CSV (ta sama cena przez cały okres danych)."""

    def __init__(self, config_path: str, years: range):
        df = pd.read_csv(config_path, dtype={"tariff": str})
        # Arkusze kalkulacyjne dopisują na końcu puste wiersze (",,,,,,,").
        self.tariffs_df = df.dropna(subset=["tariff"]) if "tariff" in df else df
        self.holidays = holidays.Poland(years=years)
        # Strefa i ceny zależą tylko od (taryfa, typ dnia, godzina) - cache
        # oszczędza wielokrotnego filtrowania DataFrame dla każdej godziny danych.
        self._zone_cache: Dict[Tuple[str, str, int], Tuple] = {}

    def get_zone_and_price(
        self, timestamp: datetime, tariff: str
    ) -> Optional[Tuple[str, float, float]]:
        """Zwraca nazwę strefy, cenę za energię i cenę za dystrybucję dla podanego znacznika czasu i taryfy."""
        day_type = (
            "weekend"
            if timestamp.weekday() >= 5 or timestamp in self.holidays
            else "weekday"
        )
        hour = timestamp.hour
        key = (tariff.lower(), day_type, hour)
        if key not in self._zone_cache:
            self._zone_cache[key] = self._resolve_zone(tariff, day_type, hour)
        return self._zone_cache[key]

    def _resolve_zone(
        self, tariff: str, day_type: str, hour: int
    ) -> Tuple[Optional[str], float, float]:
        rules = self.tariffs_df[self.tariffs_df["tariff"].str.lower() == tariff.lower()]
        if not rules.empty and "all" in rules["day_type"].unique():
            day_type = "all"

        applicable_rules = rules[rules["day_type"] == day_type]

        for _, rule in applicable_rules.iterrows():
            start = rule["start_hour"]
            end = rule["end_hour"]
            # Standard case: e.g., 8 <= 10 < 16
            if start < end and start <= hour < end:
                return rule["zone_name"], rule["energy_price"], rule["dist_price"]
            # Overnight case: e.g., 22 <= 23 < 24 or 0 <= 0 < 6
            elif start > end and (hour >= start or hour < end):
                return rule["zone_name"], rule["energy_price"], rule["dist_price"]

        return None, 0.0, 0.0

    def get_fixed_fee(self, tariff: str) -> float:
        """Zwraca stałą opłatę miesięczną dla danej taryfy."""
        rules = self.tariffs_df[self.tariffs_df["tariff"].str.lower() == tariff.lower()]
        if not rules.empty:
            return rules.iloc[0]["dist_fee"]
        return 0.0

    def get_all_tariffs(self) -> List[str]:
        """Zwraca listę wszystkich dostępnych taryf."""
        return self.tariffs_df["tariff"].unique().tolist()

    def get_zone(self, timestamp: datetime, tariff: str) -> Optional[str]:
        """Zwraca nazwę strefy dla podanego znacznika czasu i taryfy."""
        return self.get_zone_and_price(timestamp, tariff)[0]

    def get_most_expensive_zone(
        self, timestamp: datetime, tariff: str
    ) -> Optional[str]:
        """Zwraca nazwę najdroższej strefy taryfy (ceny nie zależą od daty)."""
        rules = self.tariffs_df[self.tariffs_df["tariff"].str.lower() == tariff.lower()]
        if rules.empty:
            return None
        total_price = rules["energy_price"] + rules["dist_price"]
        return rules.loc[total_price.idxmax()]["zone_name"]

    def get_limit_start(self, timestamp: datetime, tariff: str) -> Optional[datetime]:
        """Początek okresu limitu kWh obejmującego datę (tu: brak limitów)."""
        return None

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
        """Wycenia pobór z sieci godzina po godzinie i liczy opłaty stałe."""
        rows = [self.get_zone_and_price(ts, tariff) for ts in timestamps]
        prices_by_zone: Dict[Optional[str], set] = {}
        for zone, energy_price, dist_price in rows:
            prices_by_zone.setdefault(zone, set()).add((energy_price, dist_price))
        return ConsumptionPricing(
            zones=[row[0] for row in rows],
            energy_prices=[row[1] for row in rows],
            dist_prices=[row[2] for row in rows],
            fixed_fee=self.get_fixed_fee(tariff)
            * count_months(timestamps[0], timestamps[-1]),
            # Strefa z jedną ceną: bez dzielenia, żeby nie wprowadzać zaokrągleń.
            average_zone_prices=any(len(p) > 1 for p in prices_by_zone.values()),
        )
