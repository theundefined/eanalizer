import unittest
import os
import json
import tempfile
import shutil
from io import StringIO
from pathlib import Path
from unittest.mock import patch, MagicMock
from datetime import datetime

from eanalizer.data_loader import load_from_enea_csv
from eanalizer.price_fetcher import get_hourly_rce_prices
import pandas as pd
from eanalizer.core import (
    run_rce_analysis,
    run_full_analysis,
    run_tariff_comparison,
    print_analysis_summary,
    calculate_optimal_capacity,
    find_missing_hours,
    resolve_predefined_period,
    aggregate_monthly_data,
    print_monthly_summary,
)
from eanalizer.tariffs import TariffManager
from eanalizer.models import EnergyData
from eanalizer.config import AppConfig

# Przykładowa odpowiedź JSON z API PSE dla jednego dnia
FAKE_API_RESPONSE = {
    "value": [
        {"dtime": "2024-07-01 00:15:00", "rce_pln": 400.0},
        {"dtime": "2024-07-01 00:30:00", "rce_pln": 400.0},
        {"dtime": "2024-07-01 00:45:00", "rce_pln": 400.0},
        {"dtime": "2024-07-01 01:00:00", "rce_pln": 400.0},
        {"dtime": "2024-07-01 01:15:00", "rce_pln": 800.0},
        {"dtime": "2024-07-01 01:30:00", "rce_pln": 800.0},
        {"dtime": "2024-07-01 01:45:00", "rce_pln": 800.0},
        {"dtime": "2024-07-01 02:00:00", "rce_pln": 800.0},
    ]
}


class TestCoreFunctionality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create a temporary directory to hold all test-related subdirectories
        cls.test_base_dir = tempfile.mkdtemp()

        # Create specific directories for config, data, and cache
        cls.config_dir = Path(cls.test_base_dir) / "config"
        cls.data_dir = Path(cls.test_base_dir) / "data"
        cls.cache_dir = Path(cls.test_base_dir) / "cache"

        cls.config_dir.mkdir()
        cls.data_dir.mkdir()
        cls.cache_dir.mkdir()

        # Create a dummy tariffs file inside the temporary config directory
        tariffs_path = cls.config_dir / "tariffs.csv"
        with open(tariffs_path, "w") as f:
            f.write(
                "tariff,zone_name,day_type,start_hour,end_hour,energy_price,dist_price,dist_fee\n"
            )
            f.write("G12w,szczytowa,weekday,6,21,0.78,0.30,10.0\n")
            f.write("G12w,pozaszczytowa,weekday,0,6,0.46,0.30,10.0\n")
            f.write("G12w,pozaszczytowa,weekday,21,24,0.46,0.30,10.0\n")
            f.write("G12w,pozaszczytowa,weekend,0,24,0.46,0.30,10.0\n")

        # Create a test AppConfig instance with the new structure
        cls.test_config = AppConfig(
            config_dir=cls.config_dir,
            data_dir=cls.data_dir,
            cache_dir=cls.cache_dir,
        )

        cls.tariff_manager = TariffManager(
            str(cls.test_config.tariffs_file), years=range(2024, 2025)
        )
        cls.test_data = load_from_enea_csv("tests/test_data.csv")

    @classmethod
    def tearDownClass(cls):
        # Clean up the base temporary directory
        shutil.rmtree(cls.test_base_dir)

    def test_data_loading(self):
        self.assertEqual(len(self.test_data), 5)
        self.assertEqual(self.test_data[0].pobor_przed, 1.0)

    @patch("urllib.request.urlopen")
    def test_rce_fetching_and_analysis(self, mock_urlopen):
        """Testuje cały proces pobierania, cachowania i analizy cen RCE."""
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(FAKE_API_RESPONSE).encode()
        mock_urlopen.return_value.__enter__.return_value = mock_response

        test_date_str = "2024-07-01"
        cache_file = self.test_config.cache_dir / f"{test_date_str}.json"

        if os.path.exists(cache_file):
            os.remove(cache_file)

        prices = get_hourly_rce_prices(
            datetime(2024, 7, 1),
            datetime(2024, 7, 1),
            cache_dir=self.test_config.cache_dir,
        )

        mock_urlopen.assert_called_once()
        self.assertTrue(os.path.exists(cache_file))
        self.assertAlmostEqual(prices[datetime(2024, 7, 1, 0, 0)], 0.4)
        # "dtime" z API PSE to koniec kwadransa: 01:00 zamyka godzinę 00:00-01:00,
        # więc godzina 01:00 to wyłącznie kwadranse 01:15-02:00 (800 zł/MWh).
        self.assertAlmostEqual(prices[datetime(2024, 7, 1, 1, 0)], 0.8)

        test_energy_data = [d for d in self.test_data if d.timestamp.day == 1]
        test_energy_data[0].timestamp = datetime(2024, 7, 1, 0, 0)
        test_energy_data[1].timestamp = datetime(2024, 7, 1, 1, 0)
        test_energy_data = test_energy_data[:2]

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()
        run_rce_analysis(test_energy_data, prices)
        sys.stdout = original_stdout

        output = captured_output.getvalue()
        self.assertIn("SUMARYCZNY KOSZT energii pobranej: 0.40 zł", output)
        self.assertIn("SUMARYCZNY PRZYCHÓD z energii oddanej: 2.00 zł", output)

    @patch("urllib.request.urlopen")
    def test_rce_fetch_failure_is_not_cached(self, mock_urlopen):
        """
        Testuje, że nieudane pobranie cen RCE (błąd sieci/API) nie jest trwale
        zapisywane w cache jako pusty wynik - kolejne uruchomienie musi
        spróbować pobrać dane ponownie, zamiast na stałe zakładać ich brak.
        """
        test_date_str = "2024-08-01"
        cache_file = self.test_config.cache_dir / f"{test_date_str}.json"
        if cache_file.exists():
            cache_file.unlink()

        mock_urlopen.side_effect = ConnectionError("Connection error")
        prices = get_hourly_rce_prices(
            datetime(2024, 8, 1),
            datetime(2024, 8, 1),
            cache_dir=self.test_config.cache_dir,
        )
        self.assertEqual(prices, {})
        self.assertFalse(cache_file.exists())

        # Kolejne uruchomienie (np. po odzyskaniu łączności) musi ponownie
        # spróbować pobrać dane, a nie polegać na trwale "zatrutym" cache.
        mock_urlopen.side_effect = None
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read.return_value = json.dumps(
            {
                "value": [
                    {"dtime": "2024-08-01 00:15:00", "rce_pln": 400.0},
                    {"dtime": "2024-08-01 00:30:00", "rce_pln": 400.0},
                ]
            }
        ).encode()
        mock_urlopen.return_value.__enter__.return_value = mock_response

        prices = get_hourly_rce_prices(
            datetime(2024, 8, 1),
            datetime(2024, 8, 1),
            cache_dir=self.test_config.cache_dir,
        )
        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertTrue(cache_file.exists())
        self.assertIn(datetime(2024, 8, 1, 0, 0), prices)

    def test_net_metering_cascade_logic(self):
        """Testuje kaskadową logikę rozliczeń net-metering między strefami."""
        test_data = [self.test_data[3], self.test_data[2]]
        test_data.append(
            EnergyData(
                timestamp=datetime(2024, 5, 2, 12, 0),
                pobor_przed=0,
                oddanie_przed=5.0,
                pobor=0,
                oddanie=5.0,
            )
        )

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()

        summary, _ = run_full_analysis(
            data=test_data,
            capacity=0,
            tariff="G12w",
            tariff_manager=self.tariff_manager,  # Pass the tariff_manager
            net_metering_ratio=0.8,
        )
        print_analysis_summary(summary, 0, "G12w", 0.8)

        sys.stdout = original_stdout
        output = captured_output.getvalue()

        # Wysoka: oddanie 5 * 0.8 = 4. Pobor 2.5. Rollover 1.5
        # Niska: pobor 2.0. Kredyt 1.5. Do zaplaty 0.5. Koszt 0.5 * 0.76 = 0.38
        self.assertIn("Kredyt z poprzedniej strefy: 1.500 kWh", output)
        self.assertIn("Energia do opłacenia w strefie: 0.500 kWh", output)
        self.assertIn("SUMARYCZNY KOSZT (po rozliczeniu): 10.38 zł", output)

    def test_optimal_capacity_g12w_arbitrage_on_net_export_day(self):
        """
        Testuje obliczanie pojemności dla arbitrażu nawet w dniu,
        który jest ogólnie dniem eksportu netto.
        """
        # Net-export day, but with consumption during the high-price zone
        test_data = [
            EnergyData(
                timestamp=datetime(2024, 5, 2, 12, 0),
                pobor_przed=5.0,
                oddanie_przed=0.0,
                pobor=5.0,
                oddanie=0.0,
            ),
            EnergyData(
                timestamp=datetime(2024, 5, 2, 4, 0),
                pobor_przed=0.0,
                oddanie_przed=10.0,
                pobor=0.0,
                oddanie=10.0,
            ),
        ]
        # Daily data: pobor=5, oddanie=10 -> net export
        daily_df = pd.DataFrame(
            [
                {
                    "date": datetime(2024, 5, 2).date(),
                    "pobor_przed": 5.0,
                    "oddanie_przed": 10.0,
                    "pobor": 0.0,
                    "oddanie": 5.0,
                }
            ]
        )

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()

        calculate_optimal_capacity(
            hourly_data=test_data,
            daily_data=daily_df,
            tariff_manager=self.tariff_manager,
            tariff="G12w",
        )

        sys.stdout = original_stdout
        output = captured_output.getvalue()

        # The capacity for arbitrage should still be 5.0, as this is the consumption
        # in the high-price zone that could be shifted.
        self.assertIn("Pojemność wymagana dla arbitrażu taryfowego: 5.000 kWh", output)

    def test_find_missing_hours_annotates_dst_spring_gap(self):
        """
        Brak godziny w dniu zmiany czasu na letni (ostatnia niedziela marca) powinien
        być oznaczony jako prawdopodobnie oczekiwany, a nie zwykły błąd w danych.
        """
        # 2023-03-26 to ostatnia niedziela marca (zmiana czasu); godzina 01:00 nie istnieje.
        test_data = [
            EnergyData(
                timestamp=datetime(2023, 3, 26, hour),
                pobor_przed=0,
                oddanie_przed=0,
                pobor=0,
                oddanie=0,
            )
            for hour in range(24)
            if hour != 1
        ]

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()
        find_missing_hours(test_data, "2023-03-26", "2023-03-26")
        sys.stdout = original_stdout

        output = captured_output.getvalue()
        self.assertIn("Brak danych dla godziny: 2023-03-26 01:00", output)
        self.assertIn(
            "2023-03-26 01:00 (prawdopodobnie zmiana czasu na letni, a nie błąd w danych)",
            output,
        )

    def test_find_missing_hours_does_not_annotate_regular_gap(self):
        """Zwykły brak danych (poza dniem zmiany czasu) nie powinien mieć adnotacji o DST."""
        test_data = [
            EnergyData(
                timestamp=datetime(2023, 6, 15, hour),
                pobor_przed=0,
                oddanie_przed=0,
                pobor=0,
                oddanie=0,
            )
            for hour in range(24)
            if hour != 10
        ]

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()
        find_missing_hours(test_data, "2023-06-15", "2023-06-15")
        sys.stdout = original_stdout

        output = captured_output.getvalue()
        self.assertIn("Brak danych dla godziny: 2023-06-15 10:00", output)
        self.assertNotIn("prawdopodobnie zmiana czasu", output)

    def _make_data_ending_on(self, end_date, start_date=datetime(2000, 1, 1).date()):
        """
        Pomocnicza lista danych rozpoczynająca się bardzo wcześnie (domyślnie
        2000-01-01, by nie ograniczać wyliczonych okresów) i kończąca się na
        podanej dacie.
        """
        return [
            EnergyData(
                timestamp=datetime(
                    start_date.year, start_date.month, start_date.day, 12
                ),
                pobor_przed=0,
                oddanie_przed=0,
                pobor=0,
                oddanie=0,
            ),
            EnergyData(
                timestamp=datetime(end_date.year, end_date.month, end_date.day, 12),
                pobor_przed=0,
                oddanie_przed=0,
                pobor=0,
                oddanie=0,
            ),
        ]

    def test_resolve_predefined_period_last_365_days(self):
        """
        'ostatnie 365 dni' powinno być liczone wstecz od ostatniej dostępnej daty
        w danych, a nie od dzisiejszej daty.
        """
        data = self._make_data_ending_on(datetime(2026, 7, 31).date())
        start, end = resolve_predefined_period(data, okres="ostatnie-365-dni")
        self.assertEqual(start, "2025-08-01")
        self.assertEqual(end, "2026-07-31")

    def test_resolve_predefined_period_last_30_days(self):
        data = self._make_data_ending_on(datetime(2026, 7, 31).date())
        start, end = resolve_predefined_period(data, okres="ostatnie-30-dni")
        self.assertEqual(start, "2026-07-02")
        self.assertEqual(end, "2026-07-31")

    def test_resolve_predefined_period_ostatnie_dni_custom(self):
        data = self._make_data_ending_on(datetime(2026, 7, 31).date())
        start, end = resolve_predefined_period(data, ostatnie_dni=10)
        self.assertEqual(start, "2026-07-22")
        self.assertEqual(end, "2026-07-31")

    def test_resolve_predefined_period_biezacy_miesiac(self):
        data = self._make_data_ending_on(datetime(2026, 7, 15).date())
        start, end = resolve_predefined_period(data, okres="biezacy-miesiac")
        self.assertEqual(start, "2026-07-01")
        self.assertEqual(end, "2026-07-15")

    def test_resolve_predefined_period_poprzedni_miesiac(self):
        data = self._make_data_ending_on(datetime(2026, 7, 15).date())
        start, end = resolve_predefined_period(data, okres="poprzedni-miesiac")
        self.assertEqual(start, "2026-06-01")
        self.assertEqual(end, "2026-06-30")

    def test_resolve_predefined_period_poprzedni_miesiac_na_poczatku_roku(self):
        """Przejście przez granicę roku: poprzedni miesiąc dla stycznia to grudzień."""
        data = self._make_data_ending_on(datetime(2026, 1, 10).date())
        start, end = resolve_predefined_period(data, okres="poprzedni-miesiac")
        self.assertEqual(start, "2025-12-01")
        self.assertEqual(end, "2025-12-31")

    def test_resolve_predefined_period_biezacy_rok(self):
        data = self._make_data_ending_on(datetime(2026, 7, 15).date())
        start, end = resolve_predefined_period(data, okres="biezacy-rok")
        self.assertEqual(start, "2026-01-01")
        self.assertEqual(end, "2026-07-15")

    def test_resolve_predefined_period_poprzedni_rok(self):
        data = self._make_data_ending_on(datetime(2026, 7, 15).date())
        start, end = resolve_predefined_period(data, okres="poprzedni-rok")
        self.assertEqual(start, "2025-01-01")
        self.assertEqual(end, "2025-12-31")

    def test_resolve_predefined_period_empty_data_raises(self):
        with self.assertRaises(ValueError):
            resolve_predefined_period([], okres="ostatnie-30-dni")

    def test_resolve_predefined_period_clamps_to_earliest_data(self):
        """
        Gdy żądany okres (np. ostatnie 365 dni) wykracza poza dostępną historię
        danych, początek okresu powinien zostać przycięty do najstarszego
        dostępnego rekordu, zamiast zgłaszać tysiące pozornie brakujących godzin.
        """
        data = self._make_data_ending_on(
            datetime(2026, 7, 31).date(), start_date=datetime(2026, 6, 1).date()
        )
        start, end = resolve_predefined_period(data, okres="ostatnie-365-dni")
        self.assertEqual(start, "2026-06-01")
        self.assertEqual(end, "2026-07-31")

    def test_tariff_comparison_shows_cost_breakdown(self):
        """
        Porównanie taryf powinno pokazywać rozbicie na koszt energii i opłaty
        stałe (abonament), a nie tylko sumę całkowitą.
        """
        expected_summary, _ = run_full_analysis(
            data=self.test_data,
            capacity=0,
            tariff_manager=self.tariff_manager,
            tariff="G12w",
            net_metering_ratio=None,
            storage_efficiency=1.0,
        )
        expected_total = expected_summary["calkowity_koszt"]
        expected_fixed = expected_summary["oplaty_stale"]
        expected_energy = expected_total - expected_fixed

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()
        run_tariff_comparison(
            data=self.test_data,
            tariff_manager=self.tariff_manager,
            capacity=0,
            net_metering_ratio=None,
            storage_efficiency=1.0,
        )
        sys.stdout = original_stdout
        output = captured_output.getvalue()

        self.assertIn(
            f"Taryfa G12w : {expected_total:>10.2f} zł "
            f"(energia: {expected_energy:>9.2f} zł, opłaty stałe: {expected_fixed:>8.2f} zł)",
            output,
        )

    def test_aggregate_monthly_data_sums_per_month(self):
        data = [
            EnergyData(
                timestamp=datetime(2024, 5, 1, 4),
                pobor_przed=1.0,
                oddanie_przed=0.0,
                pobor=1.0,
                oddanie=0.0,
            ),
            EnergyData(
                timestamp=datetime(2024, 5, 15, 10),
                pobor_przed=2.0,
                oddanie_przed=1.0,
                pobor=1.5,
                oddanie=0.5,
            ),
            EnergyData(
                timestamp=datetime(2024, 6, 1, 4),
                pobor_przed=3.0,
                oddanie_przed=0.0,
                pobor=3.0,
                oddanie=0.0,
            ),
        ]

        monthly_df = aggregate_monthly_data(data)

        self.assertEqual(list(monthly_df["miesiac"]), ["2024-05", "2024-06"])
        may_row = monthly_df[monthly_df["miesiac"] == "2024-05"].iloc[0]
        self.assertAlmostEqual(may_row["pobor_przed"], 3.0)
        self.assertAlmostEqual(may_row["oddanie_przed"], 1.0)
        self.assertAlmostEqual(may_row["pobor"], 2.5)
        self.assertAlmostEqual(may_row["oddanie"], 0.5)
        june_row = monthly_df[monthly_df["miesiac"] == "2024-06"].iloc[0]
        self.assertAlmostEqual(june_row["pobor_przed"], 3.0)

    def test_aggregate_monthly_data_empty_input(self):
        self.assertTrue(aggregate_monthly_data([]).empty)

    def test_print_monthly_summary_shows_totals(self):
        monthly_df = aggregate_monthly_data(self.test_data)

        import sys
        from io import StringIO

        original_stdout = sys.stdout
        sys.stdout = captured_output = StringIO()
        print_monthly_summary(monthly_df)
        sys.stdout = original_stdout
        output = captured_output.getvalue()

        self.assertIn("2024-05", output)
        self.assertIn("RAZEM", output)

    def test_storage_savings_exclude_hourly_balancing(self):
        """
        "Zaoszczędzona energia dzięki magazynowi" to energia pobrana z magazynu,
        a nie autokonsumpcja, która wynika z samego bilansowania godzinowego.
        """
        data = [
            EnergyData(datetime(2024, 7, 1, 10), 1.0, 1.5, 0.0, 0.5),
            EnergyData(datetime(2024, 7, 1, 20), 2.0, 0.0, 2.0, 0.0),
        ]
        summary, _ = run_full_analysis(data, 10.0, self.tariff_manager, "G12w")
        with patch("sys.stdout", StringIO()) as out:
            print_analysis_summary(summary, 10.0, "G12w", None)
        self.assertIn("dzieki magazynowi: 0.500 kWh", out.getvalue())


class TestRcePrices(unittest.TestCase):
    def setUp(self):
        self.cache_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.cache_dir)

    @staticmethod
    def _day(date_str):
        return [{"dtime": f"{date_str} 05:15:00", "rce_pln": 400.0}]

    @patch("eanalizer.price_fetcher._fetch_daily_rce_from_api")
    def test_last_day_is_fetched_when_data_ends_at_earlier_hour(self, mock_fetch):
        """Dane od 10:00 do 05:00 innego dnia - ostatni dzień też potrzebuje cen."""
        mock_fetch.side_effect = self._day
        prices = get_hourly_rce_prices(
            datetime(2024, 8, 1, 10), datetime(2024, 8, 3, 5), self.cache_dir
        )
        self.assertEqual(
            [c.args[0] for c in mock_fetch.call_args_list],
            ["2024-08-01", "2024-08-02", "2024-08-03"],
        )
        self.assertAlmostEqual(prices[datetime(2024, 8, 3, 5)], 0.4)

    @patch("eanalizer.price_fetcher._fetch_daily_rce_from_api")
    def test_empty_response_is_not_cached(self, mock_fetch):
        """Odpowiedź sprzed publikacji cen nie może na stałe wyzerować dnia."""
        day = datetime(2024, 8, 1)
        cache_file = self.cache_dir / "2024-08-01.json"
        mock_fetch.return_value = []
        self.assertEqual(get_hourly_rce_prices(day, day, self.cache_dir), {})
        self.assertFalse(cache_file.exists())

        # Pusty plik zapisany przez starszą wersję też nie blokuje pobrania.
        cache_file.write_text("[]")
        mock_fetch.return_value = self._day("2024-08-01")
        prices = get_hourly_rce_prices(day, day, self.cache_dir)
        self.assertAlmostEqual(prices[datetime(2024, 8, 1, 5)], 0.4)
        self.assertEqual(json.loads(cache_file.read_text()), mock_fetch.return_value)
