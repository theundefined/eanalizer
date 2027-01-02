import csv
import io
import tempfile
import unittest
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path

from eanalizer.config import LEGACY_DEFAULT_TARIFFS
from eanalizer.core import run_full_analysis, run_tariff_comparison
from eanalizer.enea_tariffs import (
    DATA_FILE,
    EneaTariffs,
    HouseholdSettings,
    HouseholdTariffs,
    RateTable,
)
from eanalizer.models import EnergyData
from eanalizer.netbilling import settle_net_billing

YEARS = range(2020, 2029)
TODAY = date(2027, 1, 2)


def hourly(start, end, pobor=0.0, oddanie=0.0):
    """Rekordy godzinowe [start, end); pobor/oddanie: liczba albo funkcja czasu."""
    records = []
    ts = start
    while ts < end:
        p = pobor(ts) if callable(pobor) else pobor
        o = oddanie(ts) if callable(oddanie) else oddanie
        records.append(EnergyData(ts, p, o, max(p - o, 0.0), max(o - p, 0.0)))
        ts += timedelta(hours=1)
    return records


def enea(**settings):
    return EneaTariffs(YEARS, HouseholdSettings(**settings), today=TODAY)


def prices(tariffs, tariff, ts, **kwargs):
    """(energia, dystrybucja) brutto pojedynczej godziny z poborem 1 kWh."""
    pricing = tariffs.price_consumption(tariff, [ts], [1.0], [0.0], **kwargs)
    return pricing.energy_prices[0], pricing.dist_prices[0]


def month_fee(tariffs, year, month, prosument=False):
    ts = datetime(year, month, 15)
    return tariffs.price_consumption(
        "G11", [ts], [0.0], [0.0], prosument=prosument
    ).fixed_fee


class TestRateData(unittest.TestCase):
    def test_periods_are_continuous_and_complete(self):
        """Każdy składnik ma dokładnie jedną stawkę na każdy dzień 2021-2027."""
        groups = defaultdict(list)
        with open(DATA_FILE, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                self.assertTrue(row["zrodlo"], row)
                self.assertGreaterEqual(float(row["wartosc_netto"]), 0)
                key = tuple(row[k] for k in ("skladnik", "grupa", "strefa", "wariant"))
                groups[key].append((row["valid_from"], row["valid_to"]))
        expected = defaultdict(lambda: ("2021-01-01", "2027-12-31"))
        for skladnik in (
            "energia_zamrozona_w_limicie",
            "siec_zmienna_zamrozona_w_limicie",
            "siec_stala_zamrozona_w_limicie",
            "jakosciowa_zamrozona_w_limicie",
            "limit_zamrozenia",
            "ponad-limit",
        ):
            expected[skladnik] = ("2023-01-01", "2024-06-30")
        expected["bez-limitu"] = ("2024-07-01", "2025-12-31")
        for key, spans in groups.items():
            with self.subTest(key):
                spans.sort()
                name = key[3] if key[0] == "energia_cena_maksymalna" else key[0]
                self.assertEqual((spans[0][0], spans[-1][1]), expected[name])
                for (_, end), (start, _) in zip(spans, spans[1:]):
                    self.assertEqual(
                        date.fromisoformat(end) + timedelta(days=1),
                        date.fromisoformat(start),
                    )

    def test_missing_rate_is_an_error_not_zero(self):
        with self.assertRaises(ValueError):
            RateTable().get(date(2025, 1, 1), "mocowa", "G11", "", "nieznany")

    def test_every_setting_combination_has_rates(self):
        rates = RateTable()
        for fazy in (1, 3):
            for zuzycie in (100, 500, 1200, 1201, 2800, 2801, None):
                for okres in (1, 2, 6, 12):
                    for limit in ("podstawowy", "niepelnosprawnosc", "rolnik-kdr"):
                        settings = HouseholdSettings(fazy, zuzycie, okres, limit)
                        tariffs = EneaTariffs(
                            range(2025, 2026), settings, today=TODAY, rates=rates
                        )
                        for tariff in tariffs.get_all_tariffs():
                            for prosument in (False, True):
                                for period in tariffs.periods(tariff, prosument):
                                    self.assertGreater(period.fixed_fee, 0)
                                    for zone in period.energy:
                                        self.assertGreater(period.energy[zone], 0)
                                        self.assertGreater(period.dist[zone], 0)


class TestPricesInTime(unittest.TestCase):
    def assertPrices(self, tariff, ts, energy, dist):
        got = prices(enea(), tariff, ts)
        self.assertAlmostEqual(got[0], energy, 9, f"{tariff} {ts} energia")
        self.assertAlmostEqual(got[1], dist, 9, f"{tariff} {ts} dystrybucja")

    def test_year_boundaries_g11(self):
        v, w = 1.23, 1.05
        for ts, energy, dist in [
            (datetime(2021, 1, 31, 23), 0.3015 * v, (0.1694 + 0.0133 + 0.0022) * v),
            (datetime(2021, 2, 1, 0), 0.3015 * v, (0.1648 + 0.0102 + 0.0022) * v),
            (datetime(2021, 12, 31, 23), 0.3015 * v, (0.1648 + 0.0102 + 0.0022) * v),
            (datetime(2022, 1, 1, 0), 0.4142 * w, (0.1745 + 0.0095 + 0.00496) * w),
            (datetime(2022, 3, 1, 23), 0.4142 * w, (0.1745 + 0.0095 + 0.00496) * w),
            (datetime(2022, 3, 2, 0), 0.4092 * w, (0.1745 + 0.0095 + 0.00496) * w),
            (datetime(2022, 12, 31, 23), 0.4092 * w, (0.1745 + 0.0095 + 0.00496) * w),
            # w limicie: ceny zamrożone (akcyza w cenie), kogeneracyjna bieżąca
            (datetime(2023, 1, 1, 0), 0.4142 * v, (0.1745 + 0.0095 + 0.00496) * v),
            (datetime(2023, 12, 31, 23), 0.4142 * v, (0.1745 + 0.0095 + 0.00496) * v),
            (datetime(2024, 1, 1, 0), 0.4142 * v, (0.1745 + 0.0095 + 0.00618) * v),
            (datetime(2024, 6, 30, 23), 0.4142 * v, (0.1745 + 0.0095 + 0.00618) * v),
            (datetime(2024, 7, 1, 0), 0.505 * v, (0.2486 + 0.0314 + 0.00618) * v),
            (datetime(2024, 12, 31, 23), 0.505 * v, (0.2486 + 0.0314 + 0.00618) * v),
            (datetime(2025, 1, 1, 0), 0.505 * v, (0.2456 + 0.0321 + 0.0065) * v),
            (datetime(2025, 12, 31, 23), 0.505 * v, (0.2456 + 0.0321 + 0.0065) * v),
            (datetime(2026, 1, 31, 23), 0.503 * v, (0.2456 + 0.0331 + 0.0103) * v),
            (datetime(2026, 2, 1, 0), 0.503 * v, (0.2456 + 0.0332 + 0.0103) * v),
            (datetime(2026, 12, 31, 23), 0.503 * v, (0.2456 + 0.0332 + 0.0103) * v),
            (datetime(2027, 1, 1, 0), 0.503 * v, (0.2406 + 0.0358 + 0.00981) * v),
        ]:
            with self.subTest(ts=ts):
                self.assertPrices("G11", ts, energy, dist)

    def test_max_price_does_not_raise_cheaper_zones(self):
        """Cena maksymalna 0,50: dla tańszych stref niższa cena taryfowa."""
        day, night = datetime(2025, 10, 7, 10), datetime(2025, 10, 7, 2)
        tariffs = enea()
        self.assertAlmostEqual(prices(tariffs, "G12", day)[0], 0.505 * 1.23)
        self.assertAlmostEqual(prices(tariffs, "G12", night)[0], 0.389 * 1.23)
        self.assertAlmostEqual(prices(tariffs, "G12w", night)[0], 0.399 * 1.23)

    def test_zones_follow_hours_weekends_and_holidays(self):
        tariffs = enea()
        for ts, g12, g12w in [
            (datetime(2023, 4, 4, 5), "nocna", "pozaszczytowa"),
            (datetime(2023, 4, 4, 6), "dzienna", "szczytowa"),
            (datetime(2023, 4, 4, 13), "nocna", "szczytowa"),
            (datetime(2023, 4, 4, 15), "dzienna", "szczytowa"),
            (datetime(2023, 4, 4, 21), "dzienna", "pozaszczytowa"),
            (datetime(2023, 4, 4, 22), "nocna", "pozaszczytowa"),
            (datetime(2023, 4, 8, 10), "dzienna", "pozaszczytowa"),  # sobota
            (datetime(2023, 5, 3, 10), "dzienna", "pozaszczytowa"),  # święto, środa
        ]:
            with self.subTest(ts=ts):
                self.assertEqual(tariffs.get_zone(ts, "g12"), g12)
                self.assertEqual(tariffs.get_zone(ts, "G12W"), g12w)
                self.assertEqual(tariffs.get_zone(ts, "G11"), "stala")

    def test_dates_outside_data_use_nearest_rates_with_warning(self):
        tariffs = enea()
        for outside, nearest, text in [
            (datetime(2020, 6, 1), datetime(2021, 1, 1), "sprzed 2021-01-01"),
            (datetime(2028, 6, 1), datetime(2027, 12, 31), "po 2027-12-31"),
        ]:
            with self.subTest(outside=outside):
                result = prices(tariffs, "G11", outside)
                self.assertEqual(result, prices(tariffs, "G11", nearest))
                self.assertGreater(min(result), 0)
                pricing = tariffs.price_consumption("G11", [outside], [1.0], [0.0])
                self.assertGreater(pricing.fixed_fee, 0)
                self.assertIn(text, " ".join(pricing.notes))

    def test_provisional_2027_is_reported(self):
        for ts, expected in [(datetime(2026, 12, 31), False), (datetime(2027, 1, 1), True)]:
            notes = enea().price_consumption("G11", [ts], [1.0], [0.0]).notes
            self.assertEqual("prowizoryczne" in " ".join(notes), expected)

    def test_current_prices_mode_ignores_history_and_freeze(self):
        tariffs = enea(ceny="biezace")
        now = prices(enea(), "G12", datetime(2027, 1, 2, 10))
        for year in (2020, 2022, 2023, 2024, 2025):
            self.assertEqual(prices(tariffs, "G12", datetime(year, 3, 7, 10)), now)
        pricing = tariffs.price_consumption(
            "G11", [datetime(2023, 1, 1)], [9999.0], [0.0]
        )
        self.assertEqual(
            (pricing.energy_prices[0], pricing.dist_prices[0]),
            prices(enea(), "G11", datetime(2027, 1, 2)),
        )
        self.assertAlmostEqual(pricing.fixed_fee, month_fee(enea(), 2027, 1))
        self.assertIn("prowizoryczne", " ".join(pricing.notes))


class TestFixedFees(unittest.TestCase):
    def assertFee(self, settings, year, month, net, vat=1.23, prosument=False):
        fee = month_fee(enea(**settings), year, month, prosument)
        self.assertAlmostEqual(fee, net * vat, 9, f"{settings} {year}-{month}")

    def test_monthly_fees(self):
        self.assertFee({}, 2022, 6, 4.66 + 13.25 + 0.33 + 3.84, vat=1.05)
        # mocowa: 0 zł od 1.07.2024 do 30.06.2025
        self.assertFee({}, 2024, 6, 4.66 + 14.90 + 0.33 + 3.84)
        self.assertFee({}, 2024, 7, 7.25 + 0.33 + 3.84)
        self.assertFee({}, 2025, 6, 7.25 + 0.33 + 3.84)
        self.assertFee({}, 2025, 7, 7.25 + 16.01 + 0.33 + 3.84)

    def test_subscription_moves_from_distribution_to_sales(self):
        for okres, abonament in [(1, 3.84), (2, 1.92), (6, 0.64), (12, 0.32)]:
            settings = {"okres_rozliczeniowy": okres}
            self.assertFee(settings, 2026, 9, 7.45 + 24.05 + abonament)
            self.assertFee(settings, 2026, 10, 7.45 + 24.05)
            self.assertFee(settings, 2026, 11, 7.45 + 24.05, prosument=True)
            # opłata w sprzedaży od 2.12.2026: 30 z 31 dni
            self.assertFee(settings, 2026, 12, 7.45 + 24.05 + 5.30 * 30 / 31)
            self.assertFee(
                settings, 2026, 12, 7.45 + 24.05 + 7.94 * 30 / 31, prosument=True
            )
            self.assertFee(settings, 2027, 1, 9.06 + 24.05 + 5.30)

    def test_phases_and_consumption_brackets(self):
        self.assertFee({"fazy": 3}, 2026, 10, 10.41 + 24.05)
        for kwh, mocowa, przejsciowa in [
            (499, 2.86, 0.02),
            (500, 6.86, 0.10),
            (1200, 6.86, 0.10),
            (1201, 11.44, 0.33),
            (2800, 11.44, 0.33),
            (2801, 16.01, 0.33),
        ]:
            self.assertFee(
                {"roczne_zuzycie": kwh}, 2025, 8, 7.25 + mocowa + przejsciowa + 3.84
            )

    def test_whole_months_are_charged(self):
        data = hourly(datetime(2022, 1, 31, 22), datetime(2022, 3, 1, 2), 0.1)
        summary, _ = run_full_analysis(data, 0.0, enea(), "G11")
        self.assertAlmostEqual(
            summary["oplaty_stale"], 3 * (4.66 + 13.25 + 0.33 + 3.84) * 1.05
        )

    def test_prosumer_is_detected_from_data(self):
        start, end = datetime(2027, 1, 1), datetime(2027, 1, 3)
        consumer, _ = run_full_analysis(hourly(start, end, 0.5), 0.0, enea(), "G11")
        prosumer, _ = run_full_analysis(
            hourly(start, end, 0.5, lambda ts: 0.1 if ts.hour == 12 else 0.0),
            0.0,
            enea(),
            "G11",
        )
        self.assertAlmostEqual(
            prosumer["oplaty_stale"] - consumer["oplaty_stale"], (7.94 - 5.30) * 1.23
        )


class TestPriceFreeze(unittest.TestCase):
    def test_example_a_g11_2023_3500_kwh(self):
        """Przykład A: 3000 kWh przez pierwsze 300 dni, potem 500 kWh."""
        last_frozen = datetime(2023, 1, 1) + timedelta(days=300)
        data = hourly(
            datetime(2023, 1, 1),
            datetime(2024, 1, 1),
            lambda ts: 10 / 24 if ts < last_frozen else 500 / 65 / 24,
        )
        tariffs = enea(fazy=3, okres_rozliczeniowy=2)
        summary, df = run_full_analysis(data, 0.0, tariffs, "G11")
        energy = (df.pobor_z_sieci * df.energy_price).sum() / 1.23
        dist = (df.pobor_z_sieci * df.dist_price).sum() / 1.23
        self.assertAlmostEqual(energy, 1242.60 + 349.00, 4)
        self.assertAlmostEqual(dist, 552.00 + 146.65 + 17.36, 4)
        # Opłata stała za pełne miesiące: w październiku 27 z 31 dni z limitem.
        network = 6.51 * (9 + 27 / 31) + 10.14 * (2 + 4 / 31)
        self.assertAlmostEqual(
            summary["oplaty_stale"] / 1.23, network + 187.20, 6
        )
        self.assertAlmostEqual(summary["calkowity_koszt"], 3174.21, 2)
        self.assertAlmostEqual(df.energy_price[0] + df.dist_price[0], 0.7419, 4)
        last = df.iloc[-1]
        self.assertAlmostEqual(last.energy_price + last.dist_price, 1.2254, 4)
        limit = summary["okresy_cen"][0]["limit"]
        self.assertAlmostEqual(limit["w_limicie"], 3000)
        self.assertAlmostEqual(limit["ponad_limit"], 500)

    def test_example_b_g12_october_2025(self):
        hours = hourly(datetime(2025, 10, 1), datetime(2025, 11, 1))
        tariffs = enea()
        zones = [tariffs.get_zone(h.timestamp, "G12") for h in hours]
        for record, zone in zip(hours, zones):
            record.pobor_przed = (
                200 / zones.count("dzienna")
                if zone == "dzienna"
                else 100 / zones.count("nocna")
            )
        _, df = run_full_analysis(hours, 0.0, tariffs, "G12")
        self.assertAlmostEqual((df.pobor_z_sieci * df.energy_price).sum(), 172.077, 6)

    def _single_hours(self, kwh, tariff="G11", start=datetime(2023, 5, 8, 10), **kw):
        timestamps = [start + timedelta(hours=i) for i in range(len(kwh))]
        return enea(**kw).price_consumption(tariff, timestamps, kwh, [0.0] * len(kwh))

    def test_hour_crossing_the_limit_is_split(self):
        frozen, over = 0.4142 * 1.23, 0.698 * 1.23
        pricing = self._single_hours([2999.0, 4.0, 1.0])
        self.assertAlmostEqual(pricing.energy_prices[0], frozen)
        self.assertAlmostEqual(pricing.energy_prices[1], (frozen + 3 * over) / 4)
        self.assertAlmostEqual(pricing.energy_prices[2], over)
        limit = pricing.periods[0]["limit"]
        self.assertAlmostEqual(limit["w_limicie"], 3000)
        self.assertAlmostEqual(limit["ponad_limit"], 4)

    def test_zero_consumption_gets_marginal_price(self):
        pricing = self._single_hours([0.0, 3000.0, 0.0])
        self.assertAlmostEqual(pricing.energy_prices[0], 0.4142 * 1.23)
        self.assertAlmostEqual(pricing.energy_prices[2], 0.698 * 1.23)

    def test_limit_variants(self):
        for name, kwh in [("niepelnosprawnosc", 3600), ("rolnik-kdr", 4000)]:
            pricing = self._single_hours([5000.0], limit_mrozenia=name)
            self.assertAlmostEqual(pricing.periods[0]["limit"]["w_limicie"], kwh)

    def test_lower_tariff_price_above_limit_only_since_2024(self):
        """2023: ponad limitem zawsze 0,6930; od 2024: niższa z cen."""
        night = datetime(2023, 5, 8, 23)
        pricing = self._single_hours([3000.0, 1.0], "G12", night)
        self.assertAlmostEqual(pricing.energy_prices[1], (0.6930 + 0.005) * 1.23)
        pricing = self._single_hours([1500.0, 1.0], "G12", datetime(2024, 5, 8, 23))
        self.assertAlmostEqual(pricing.energy_prices[1], (0.4571 + 0.005) * 1.23)

    def test_counter_resets_on_new_year(self):
        timestamps = [datetime(2023, 12, 31, 23), datetime(2024, 1, 1, 0)]
        pricing = enea().price_consumption("G11", timestamps, [3500.0, 1400.0], [0, 0])
        self.assertAlmostEqual(pricing.energy_prices[1], 0.4142 * 1.23)
        self.assertEqual(
            [round(p["limit"]["ponad_limit"]) for p in pricing.periods], [500, 0]
        )

    def test_analysis_from_mid_year_uses_earlier_consumption(self):
        data = hourly(datetime(2023, 1, 1), datetime(2024, 1, 1), 0.5)  # 4380 kWh
        first_half = [d for d in data if d.timestamp < datetime(2023, 7, 1)]
        second_half = [d for d in data if d.timestamp >= datetime(2023, 7, 1)]
        whole, _ = run_full_analysis(data, 0.0, enea(), "G11")
        first, _ = run_full_analysis(first_half, 0.0, enea(), "G11")
        second, _ = run_full_analysis(
            second_half, 0.0, enea(), "G11", history=first_half
        )
        self.assertAlmostEqual(
            first["calkowity_koszt"] + second["calkowity_koszt"],
            whole["calkowity_koszt"],
            6,
        )
        self.assertEqual(second["uwagi_cen"], [])
        alone, _ = run_full_analysis(second_half, 0.0, enea(), "G11")
        self.assertLess(alone["calkowity_koszt"], second["calkowity_koszt"])
        self.assertIn("brakuje 4344 godzin", alone["uwagi_cen"][0])

    def test_limit_exhausted_before_analysed_period(self):
        history = hourly(datetime(2023, 1, 1), datetime(2023, 7, 1), 1.0)
        data = hourly(datetime(2023, 7, 1), datetime(2023, 7, 3), 1.0)
        summary, df = run_full_analysis(data, 0.0, enea(), "G11", history=history)
        self.assertAlmostEqual(df.energy_price[0], 0.698 * 1.23)
        self.assertAlmostEqual(
            summary["oplaty_stale"], (7.25 + 13.35 + 0.33 + 3.84) * 1.23
        )
        self.assertEqual(summary["okresy_cen"][0]["limit"]["w_limicie"], 0)

    def test_storage_reduces_consumption_counted_to_limit(self):
        data = hourly(
            datetime(2023, 1, 1),
            datetime(2024, 1, 1),
            lambda ts: 1.5 if ts.hour >= 18 else 0.1,
            lambda ts: 1.0 if 10 <= ts.hour < 15 else 0.0,
        )
        used = []
        for capacity in (0.0, 5.0):
            summary, df = run_full_analysis(
                data, capacity, enea(), "G11", storage_efficiency=1.0
            )
            limit = summary["okresy_cen"][0]["limit"]
            self.assertAlmostEqual(
                limit["w_limicie"] + limit["ponad_limit"], df.pobor_z_sieci.sum()
            )
            used.append(limit["ponad_limit"])
        self.assertGreater(used[0], 0)
        self.assertLess(used[1], used[0])

    def test_row_prices_add_up_to_total_cost(self):
        data = hourly(
            datetime(2022, 11, 1),
            datetime(2024, 9, 1),
            lambda ts: 0.9 if ts.hour % 5 else 0.0,
            lambda ts: 0.5 if 10 <= ts.hour < 13 else 0.0,
        )
        for tariff in ("G11", "G12", "G12w"):
            summary, df = run_full_analysis(data, 0.0, enea(), tariff)
            cost = (df.pobor_z_sieci * (df.energy_price + df.dist_price)).sum()
            self.assertAlmostEqual(
                cost + summary["oplaty_stale"], summary["calkowity_koszt"], 6
            )
            for zone in summary["strefy"].values():
                self.assertAlmostEqual(
                    zone["price"] * zone["pobor_z_sieci"], zone["koszt_poboru"], 6
                )


class TestSettlements(unittest.TestCase):
    def test_net_metering_2023_limit_applies_after_credit(self):
        """4380 kWh poboru, kredyt 0,8 x 1000 = 800: do opłacenia 3580 kWh."""
        data = hourly(datetime(2023, 1, 1), datetime(2024, 1, 1), 0.5)
        for record in data[4000:4100]:
            record.pobor_przed, record.oddanie_przed = 0.0, 10.0
        pobor = (len(data) - 100) * 0.5
        payable = pobor - 800
        summary, _ = run_full_analysis(data, 0.0, enea(), "G11", 0.8)
        limit = summary["okresy_cen"][0]["limit"]
        self.assertAlmostEqual(limit["w_limicie"], 3000)
        self.assertAlmostEqual(limit["ponad_limit"], payable - 3000)
        frozen = (0.4142 + 0.1745 + 0.0095 + 0.00496) * 1.23
        over = (0.698 + 0.2691 + 0.0242 + 0.00496) * 1.23
        self.assertAlmostEqual(
            summary["calkowity_koszt"] - summary["oplaty_stale"],
            3000 * frozen + (payable - 3000) * over,
            6,
        )
        share = 3000 / payable
        self.assertAlmostEqual(
            summary["oplaty_stale"],
            12 * (share * 4.66 + (1 - share) * 7.25 + 13.35 + 0.33 + 3.84) * 1.23,
            6,
        )

    def test_net_metering_limit_is_proportional_to_months(self):
        data = hourly(datetime(2023, 10, 1), datetime(2024, 4, 1), 1.0)
        summary, _ = run_full_analysis(data, 0.0, enea(), "G12", 0.8)
        limits = [p["limit"]["limit"] for p in summary["okresy_cen"]]
        self.assertAlmostEqual(limits[0], 3000 * 3 / 12)
        self.assertAlmostEqual(limits[1], 1500 * 3 / 6)

    def test_net_metering_without_export_equals_shares_of_limit(self):
        """Bez oddania i poniżej limitu net-metering nic nie zmienia."""
        data = hourly(datetime(2023, 1, 1), datetime(2024, 1, 1), 0.3)
        plain, _ = run_full_analysis(data, 0.0, enea(), "G12w")
        metered, _ = run_full_analysis(data, 0.0, enea(), "G12w", 0.8)
        self.assertAlmostEqual(plain["calkowity_koszt"], metered["calkowity_koszt"], 6)

    def test_net_billing_uses_simulated_prices_and_deposit(self):
        data = hourly(
            datetime(2023, 1, 1),
            datetime(2024, 1, 1),
            1.0,
            lambda ts: 3.0 if 11 <= ts.hour < 14 else 0.0,
        )
        tariffs = enea()
        summary, df = run_full_analysis(data, 0.0, tariffs, "G12")
        rcem = {f"2023-{m:02d}": 0.3 for m in range(1, 13)}
        settled = settle_net_billing(
            df, tariffs, "G12", {}, rcem, fixed_fee=summary["oplaty_stale"]
        )
        self.assertAlmostEqual(
            settled["koszt_energii"] + settled["koszt_dystrybucji"],
            summary["calkowity_koszt"] - summary["oplaty_stale"],
            6,
        )
        self.assertGreater(settled["pokryte_depozytem"], 0)
        december = settled["miesiace"].iloc[-1]
        over = (0.698 * 1.23) * december.pobor  # cała energia ponad limitem
        self.assertAlmostEqual(december.koszt_energii, over, 6)
        # Ramka bez cen (spoza run_full_analysis) daje ten sam wynik.
        bare = df[["timestamp", "pobor_z_sieci", "oddanie_do_sieci"]]
        again = settle_net_billing(
            bare, tariffs, "G12", {}, rcem, fixed_fee=summary["oplaty_stale"]
        )
        self.assertAlmostEqual(again["calkowity_koszt"], settled["calkowity_koszt"])


    def test_comparison_describes_common_periods_once(self):
        data = hourly(datetime(2025, 6, 1), datetime(2026, 1, 2), 0.1)
        out = io.StringIO()
        with redirect_stdout(out):
            run_tariff_comparison(data, enea(), 0.0, None, 0.9)
        self.assertEqual(out.getvalue().count("--- Ceny"), 1)
        self.assertIn(
            "2025-06-01 - 2025-12-31: cena maksymalna energii "
            "(zmiany stawek: 2025-07-01, 2025-10-01)",
            out.getvalue(),
        )


class TestUserTariffsFile(unittest.TestCase):
    HEADER = LEGACY_DEFAULT_TARIFFS[0].split("\n")[0] + "\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tariffs.csv"

    def _tariffs(self, content=None):
        if content is not None:
            self.path.write_text(content, encoding="utf-8")
        return HouseholdTariffs(self.path, YEARS, today=TODAY)

    def test_no_file_uses_builtin(self):
        tariffs = self._tariffs()
        self.assertEqual(tariffs.get_all_tariffs(), ["G11", "G12", "G12w"])
        self.assertFalse(self.path.exists())

    def test_old_default_files_are_not_user_edits(self):
        ts = datetime(2022, 5, 10, 10)
        for content in LEGACY_DEFAULT_TARIFFS:
            header, *rows = content.strip().split("\n")
            for variant in (content, "\n".join([header] + rows[::-1]) + "\n"):
                tariffs = self._tariffs(variant)
                self.assertEqual(tariffs.user_tariffs, [])
                self.assertEqual(
                    prices(tariffs, "G11", ts), prices(enea(), "G11", ts)
                )
                self.assertEqual(self.path.read_text(encoding="utf-8"), variant)

    def test_file_overrides_each_tariff_separately(self):
        content = LEGACY_DEFAULT_TARIFFS[0].replace(
            "G11,stala,all,0,24,0.61254", "G11,stala,all,0,24,0.5"
        )
        content += "Moja,stala,all,0,24,0.9,0.1,5\n"
        tariffs = self._tariffs(content)
        self.assertEqual(tariffs.user_tariffs, ["G11", "Moja"])
        self.assertEqual(tariffs.get_all_tariffs(), ["G12", "G12w", "G11", "Moja"])
        for year in (2022, 2023, 2026):
            self.assertEqual(
                prices(tariffs, "g11", datetime(year, 5, 10, 10)), (0.5, 0.35547)
            )
        pricing = tariffs.price_consumption(
            "Moja", [datetime(2023, 1, 1), datetime(2023, 2, 1)], [1, 1], [0, 0]
        )
        self.assertEqual(pricing.fixed_fee, 10)
        self.assertIn("Stałe ceny z pliku", pricing.notes[0])
        ts = datetime(2022, 5, 10, 10)
        self.assertEqual(prices(tariffs, "G12", ts), prices(enea(), "G12", ts))
        out = io.StringIO()
        with redirect_stdout(out):
            run_tariff_comparison(
                hourly(ts, ts + timedelta(days=1), 1.0), tariffs, 0.0, None, 0.9
            )
        self.assertIn("--- Ceny: G12, G12w ---", out.getvalue())
        self.assertIn("--- Ceny: G11, Moja ---", out.getvalue())

    def test_rows_without_a_tariff_name_are_skipped(self):
        """Arkusz kalkulacyjny zostawia na końcu pliku puste wiersze."""
        default = self._tariffs(LEGACY_DEFAULT_TARIFFS[0] + ",,,,,,,\n")
        self.assertEqual(default.user_tariffs, [])
        own = self._tariffs(self.HEADER + "Moja,stala,all,0,24,0.9,0.1,5\n,,,,,,,\n")
        self.assertEqual(own.user_tariffs, ["Moja"])
        self.assertEqual(prices(own, "Moja", datetime(2024, 5, 10, 10)), (0.9, 0.1))

    def test_net_metering_with_several_prices_in_a_zone(self):
        """Kredyt jest rozliczany po średniej cenie strefy, nie po pierwszej."""
        tariffs = self._tariffs(
            self.HEADER
            + "Moja,dzienna,all,0,12,1.0,0.0,0\nMoja,dzienna,all,12,24,0.5,0.0,0\n"
        )
        day = datetime(2026, 5, 11)
        data = hourly(day, day + timedelta(days=1), 1.0)
        plain, _ = run_full_analysis(data, 0.0, tariffs, "Moja")
        self.assertAlmostEqual(plain["calkowity_koszt"], 18.0)
        settled, _ = run_full_analysis(data, 0.0, tariffs, "Moja", 0.8)
        self.assertAlmostEqual(settled["calkowity_koszt"], 18.0)

    def test_numeric_tariff_name(self):
        tariffs = self._tariffs(self.HEADER + "11,stala,all,0,24,0.9,0.1,5\n")
        self.assertEqual(tariffs.user_tariffs, ["11"])

    def test_unreadable_files(self):
        old = "tariff,zone_name,day_type,start_hour,end_hour,price_per_kwh\n"
        tariffs = self._tariffs(old + "G11,stala,all,0,24,0.97\n")
        self.assertTrue(tariffs.file_ignored)
        self.assertEqual(tariffs.user_tariffs, [])
        with self.assertRaisesRegex(ValueError, "brak kolumn dist_fee"):
            self._tariffs(
                "tariff,zone_name,day_type,start_hour,end_hour,energy_price,dist_price\n"
                "G11,stala,all,0,24,0.9,0.1\n"
            )
        with self.assertRaisesRegex(ValueError, "błędna liczba w taryfie G11"):
            self._tariffs(self.HEADER + "G11,stala,all,0,24,abc,0.1,1\n")


class TestHouseholdSettings(unittest.TestCase):
    def test_values_are_parsed(self):
        self.assertEqual(HouseholdSettings.from_values({}), HouseholdSettings())
        self.assertEqual(
            HouseholdSettings.from_values(
                {
                    "fazy": "3",
                    "roczne_zuzycie": "2400,5",
                    "okres_rozliczeniowy": "12",
                    "limit_mrozenia": "rolnik-kdr",
                    "ceny": "biezace",
                }
            ),
            HouseholdSettings(3, 2400.5, 12, "rolnik-kdr", "biezace"),
        )

    def test_bad_values_are_rejected(self):
        for name, value in [
            ("fazy", "2"),
            ("roczne_zuzycie", "-1"),
            ("roczne_zuzycie", "nan"),
            ("roczne_zuzycie", "inf"),
            ("roczne_zuzycie", "dużo"),
            ("okres_rozliczeniowy", "3"),
            ("limit_mrozenia", "ROD"),
            ("ceny", ""),
            ("faza", "3"),
        ]:
            with self.subTest(name=name, value=value):
                with self.assertRaisesRegex(ValueError, name):
                    HouseholdSettings.from_values({name: value})


if __name__ == "__main__":
    unittest.main()
