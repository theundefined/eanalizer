import os
import shutil
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from eanalizer.cli import main
from eanalizer.config import AppConfig


def _run_cli(argv, app_config, rce_prices=None, rcem_prices=None):
    """Uruchamia main() CLI z podanymi argumentami, mockując load_config i
    get_hourly_rce_prices (by nie wykonywać realnych zapytań sieciowych do PSE),
    oraz wymuszając identycznościową funkcję i18n `_`, by asercje na tekstach
    komunikatów nie zależały od lokalnych ustawień systemowych (locale)."""
    original_argv = sys.argv
    sys.argv = ["eanalizer"] + argv
    original_stdout = sys.stdout
    sys.stdout = captured = StringIO()
    try:
        with patch("eanalizer.cli.load_config", return_value=app_config), patch(
            "eanalizer.cli.get_hourly_rce_prices", return_value=rce_prices or {}
        ), patch(
            "eanalizer.cli.get_monthly_rcem_prices", return_value=rcem_prices or {}
        ), patch("eanalizer.cli._", new=lambda s: s):
            main()
    finally:
        sys.argv = original_argv
        sys.stdout = original_stdout
    return captured.getvalue()


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())
        self.config_dir = self.tmp_dir / "config"
        self.data_dir = self.tmp_dir / "data"
        self.cache_dir = self.tmp_dir / "cache"

        tariffs_path = self.config_dir / "tariffs.csv"
        self.app_config = AppConfig(
            config_dir=self.config_dir,
            data_dir=self.data_dir,
            cache_dir=self.cache_dir,
        )
        tariffs_path.write_text(
            "tariff,zone_name,day_type,start_hour,end_hour,energy_price,dist_price,dist_fee\n"
            "G11,stala,all,0,24,0.6,0.3,40.0\n"
            "G12,dzienna,all,6,13,0.7,0.4,46.0\n"
            "G12,nocna,all,13,15,0.4,0.2,46.0\n"
            "G12,dzienna,all,15,22,0.7,0.4,46.0\n"
            "G12,nocna,all,22,6,0.4,0.2,46.0\n",
            encoding="utf-8",
        )
        shutil.copy("tests/test_data.csv", self.data_dir / "test_data.csv")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_no_files_found(self):
        empty_data_dir = self.tmp_dir / "empty_data"
        empty_data_dir.mkdir()
        output = _run_cli(["--katalog", str(empty_data_dir)], self.app_config)
        self.assertIn("No .csv files found for processing", output)

    def test_net_billing_single_analysis(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--taryfa", "G11", "--z-netbilling"],
            self.app_config,
            rcem_prices={"2024-05": 0.3},
        )
        self.assertIn("Rozliczenie net-billing dla taryfy G11", output)
        self.assertIn("SUMARYCZNY KOSZT (net-billing)", output)
        self.assertNotIn("brak cen RCEm", output)

    def test_net_billing_tariff_comparison(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--porownaj-taryfy", "--z-netbilling"],
            self.app_config,
            rcem_prices={"2024-05": 0.3},
        )
        self.assertIn("Uwzględniono net-billing", output)
        self.assertIn("Najkorzystniejsza taryfa", output)

    def test_net_billing_conflicts_with_net_metering(self):
        original_stderr, sys.stderr = sys.stderr, StringIO()
        try:
            with self.assertRaises(SystemExit):
                _run_cli(
                    ["--katalog", str(self.data_dir), "--z-netbilling", "--z-netmetering"],
                    self.app_config,
                )
        finally:
            sys.stderr = original_stderr

    def test_legacy_tariffs_file_warning(self):
        tariffs_path = self.config_dir / "tariffs.csv"
        tariffs_path.write_text(
            tariffs_path.read_text(encoding="utf-8")
            + "G12w,szczytowa,weekday,6,22,0.8,0.38,55.0\n",
            encoding="utf-8",
        )
        output = _run_cli(["--katalog", str(self.data_dir)], self.app_config)
        self.assertIn("zawiera nieaktualne strefy czasowe", output)

    def test_single_analysis_prints_summary(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--taryfa", "G11"], self.app_config
        )
        self.assertIn("Analiza zużycia i kosztów", output)
        self.assertIn("SUMARYCZNY KOSZT", output)
        self.assertNotIn("zawiera nieaktualne strefy czasowe", output)

    def test_rce_mode_warns_about_ignored_storage_flags(self):
        output = _run_cli(
            [
                "--katalog",
                str(self.data_dir),
                "--z-cenami-rce",
                "--magazyn-fizyczny",
                "10",
                "--z-netmetering",
            ],
            self.app_config,
        )
        self.assertIn(
            "tryb --z-cenami-rce nie obsługuje symulacji magazynu ani net-meteringu",
            output,
        )

    def test_rce_mode_no_warning_without_storage_flags(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--z-cenami-rce"], self.app_config
        )
        self.assertNotIn("nie obsługuje symulacji magazynu", output)

    def test_tariff_comparison_warns_about_ignored_export_flags(self):
        output = _run_cli(
            [
                "--katalog",
                str(self.data_dir),
                "--porownaj-taryfy",
                "--eksport-dzienny",
                str(self.tmp_dir / "out.csv"),
            ],
            self.app_config,
        )
        self.assertIn(
            "tryb --porownaj-taryfy nie obsługuje eksportu danych",
            output,
        )
        self.assertIn("Porównanie taryf", output)

    def test_tariff_comparison_no_warning_without_extra_flags(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--porownaj-taryfy"], self.app_config
        )
        self.assertNotIn("nie obsługuje eksportu", output)
        self.assertIn("Porównanie taryf", output)

    def test_miesieczne_prints_monthly_table(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--miesieczne"], self.app_config
        )
        self.assertIn("Podsumowanie miesięczne", output)
        self.assertIn("2024-05", output)

    def test_eksport_miesieczny_writes_csv_file(self):
        out_path = self.tmp_dir / "miesieczne.csv"
        _run_cli(
            [
                "--katalog",
                str(self.data_dir),
                "--eksport-miesieczny",
                str(out_path),
            ],
            self.app_config,
        )
        self.assertTrue(out_path.exists())
        self.assertIn("2024-05", out_path.read_text(encoding="utf-8"))

    def test_tariff_comparison_warns_about_ignored_monthly_flags(self):
        output = _run_cli(
            [
                "--katalog",
                str(self.data_dir),
                "--porownaj-taryfy",
                "--miesieczne",
            ],
            self.app_config,
        )
        self.assertIn(
            "tryb --porownaj-taryfy nie obsługuje eksportu danych",
            output,
        )

    def test_okres_conflicts_with_data_start(self):
        with self.assertRaises(SystemExit):
            _run_cli(
                [
                    "--katalog",
                    str(self.data_dir),
                    "--okres",
                    "ostatnie-30-dni",
                    "--data-start",
                    "2024-05-01",
                ],
                self.app_config,
            )

    def test_okres_conflicts_with_ostatnie_dni(self):
        with self.assertRaises(SystemExit):
            _run_cli(
                [
                    "--katalog",
                    str(self.data_dir),
                    "--okres",
                    "ostatnie-30-dni",
                    "--ostatnie-dni",
                    "10",
                ],
                self.app_config,
            )

    def test_ostatnie_dni_musi_byc_dodatnie(self):
        with self.assertRaises(SystemExit):
            _run_cli(
                ["--katalog", str(self.data_dir), "--ostatnie-dni", "0"],
                self.app_config,
            )

    def test_ostatnie_dni_resolves_range_from_last_data_date(self):
        """
        test_data.csv zawiera dane od 2024-05-01 do 2024-05-04. --ostatnie-dni 2
        powinno wyznaczyć zakres liczony wstecz od 2024-05-04 (ostatniej daty w
        danych), a nie od dzisiejszej daty, i przekazać go dalej do filtrowania.
        """
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--ostatnie-dni", "2"],
            self.app_config,
        )
        self.assertIn(
            "Wybrany okres: 2024-05-03 — 2024-05-04",
            output,
        )
        self.assertIn(
            "Filtrowanie danych w zakresie od 2024-05-03 do 2024-05-04",
            output,
        )

    def test_okres_clamps_start_to_earliest_available_data(self):
        """
        test_data.csv ma dane tylko od 2024-05-01. --okres ostatnie-30-dni
        wyliczyłby start 2024-04-05, ale powinien zostać przycięty do
        najwcześniejszej dostępnej daty (2024-05-01), by nie zgłaszać tysięcy
        pozornie brakujących godzin sprzed zakresu danych.
        """
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--okres", "ostatnie-30-dni"],
            self.app_config,
        )
        self.assertIn(
            "Wybrany okres: 2024-05-01 — 2024-05-04",
            output,
        )

    def test_overlapping_files_are_not_counted_twice(self):
        """Ten sam okres w dwóch plikach nie może podwoić zużycia ani kosztu."""
        argv = ["--katalog", str(self.data_dir), "--taryfa", "G11"]
        single = _run_cli(argv, self.app_config)
        shutil.copy("tests/test_data.csv", self.data_dir / "kopia.csv")
        double = _run_cli(argv, self.app_config)

        def summary(output):
            return output[output.index("--- Analiza zużycia") :]

        self.assertEqual(summary(double), summary(single))
        self.assertIn("pominięto 5 powtórzonych rekordów", double)
        self.assertNotIn("różne wartości", double)

    def test_newer_file_wins_and_conflict_is_reported(self):
        newer = self.data_dir / "a_nowszy.csv"
        text = Path("tests/test_data.csv").read_text(encoding="utf-8")
        newer.write_text(text.replace('"1,0"', '"3,0"'), encoding="utf-8")
        os.utime(self.data_dir / "test_data.csv", (1_000_000, 1_000_000))
        output = _run_cli(["--katalog", str(self.data_dir)], self.app_config)
        self.assertIn("dla 1 godzin pliki podają różne wartości", output)
        # 3,0 + 2,0 + 2,5 kWh zamiast 1,0 + 2,0 + 2,5
        self.assertIn("Energia pobrana (po bilansowaniu): 7.500 kWh", output)

    def _error(self, argv):
        stderr = StringIO()
        with patch("sys.stderr", stderr), self.assertRaises(SystemExit) as ctx:
            _run_cli(["--katalog", str(self.data_dir)] + argv, self.app_config)
        self.assertEqual(ctx.exception.code, 2)
        return stderr.getvalue()

    def test_builtin_tariff_used_when_absent_from_user_file(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--taryfa", "G12w"], self.app_config
        )
        self.assertIn("2024-05-01 - 2024-05-04: mrożenie cen do limitu kWh", output)
        self.assertIn("limit 1500 kWh: w limicie", output)
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--taryfa", "G11"], self.app_config
        )
        self.assertIn(f"Stałe ceny z pliku {self.app_config.tariffs_file}", output)
        self.assertNotIn("mrożenie", output)

    def test_household_flags_override_config(self):
        self.app_config.household = {"limit_mrozenia": "rolnik-kdr"}
        argv = ["--katalog", str(self.data_dir), "--taryfa", "G12w"]
        self.assertIn("limit 2000 kWh", _run_cli(argv, self.app_config))
        output = _run_cli(
            argv + ["--limit-mrozenia", "niepelnosprawnosc"], self.app_config
        )
        self.assertIn("limit 1800 kWh", output)
        output = _run_cli(argv + ["--ceny", "biezace"], self.app_config)
        self.assertNotIn("limit", output)
        self.assertIn("dla całego okresu, bez mrożenia", output)
        single_phase = _run_cli(argv, self.app_config)
        three_phase = _run_cli(argv + ["--fazy", "3"], self.app_config)
        self.assertNotEqual(single_phase, three_phase)

    def test_invalid_household_settings_are_errors(self):
        self.assertIn("--fazy", self._error(["--fazy", "2"]))
        self.assertIn("roczne_zuzycie", self._error(["--roczne-zuzycie", "duzo"]))
        self.app_config.household = {"okres_rozliczeniowy": "3"}
        self.assertIn(
            "config.ini, [gospodarstwo]: okres_rozliczeniowy", self._error([])
        )

    def test_earlier_data_counts_towards_freeze_limit(self):
        self.app_config.tariffs_file.unlink()
        header = Path("tests/test_data.csv").read_text(encoding="utf-8").splitlines()[0]
        rows = [
            f'="2023-{m:02d}-{d:02d} {h:02d}:00";"1,0";"0,0";"1,0";"0,0"'
            for m in range(1, 7)
            for d in range(1, 29)
            for h in range(24)
        ]
        file = self.tmp_dir / "rok.csv"
        file.write_text("\n".join([header] + rows) + "\n", encoding="utf-8")
        argv = ["--pliki", str(file), "--data-start", "2023-06-01"]
        output = _run_cli(argv, self.app_config)
        self.assertIn("w limicie 0.0 kWh, ponad limit 672.0 kWh", output)
        self.assertIn("przed analizowanym okresem zużyto 3360.0 kWh", output)
        comparison = _run_cli(argv + ["--porownaj-taryfy"], self.app_config)
        self.assertIn("ponad limit 672.0 kWh", comparison)
        self.assertIn("--- Ceny: G11, G12, G12w ---", comparison)

    def test_old_format_tariffs_file_is_skipped(self):
        self.app_config.tariffs_file.write_text(
            "tariff,zone_name,day_type,start_hour,end_hour,price_per_kwh\n"
            "G11,stala,all,0,24,0.97\n",
            encoding="utf-8",
        )
        output = _run_cli(["--katalog", str(self.data_dir)], self.app_config)
        self.assertIn("ma stary, nieobsługiwany format", output)
        self.assertIn("SUMARYCZNY KOSZT", output)

    def test_unknown_tariff_is_an_error(self):
        """Literówka w nazwie taryfy dawała wynik "SUMARYCZNY KOSZT: 0.00 zł"."""
        stderr = StringIO()
        with patch("sys.stderr", stderr), self.assertRaises(SystemExit) as ctx:
            _run_cli(
                ["--katalog", str(self.data_dir), "--taryfa", "G13"], self.app_config
            )
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("Nieznana taryfa: G13", stderr.getvalue())
        self.assertIn("G11, G12", stderr.getvalue())

    def test_tariff_name_is_case_insensitive(self):
        output = _run_cli(
            ["--katalog", str(self.data_dir), "--taryfa", "g12"], self.app_config
        )
        self.assertIn("SUMARYCZNY KOSZT", output)

    def test_storage_efficiency_must_be_a_fraction(self):
        """Sprawność podana w procentach (90) tworzyła energię z niczego."""
        for value in ["90", "0", "-0.5", "nan"]:
            with self.subTest(value=value), patch("sys.stderr", StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    _run_cli(
                        [
                            "--katalog",
                            str(self.data_dir),
                            "--magazyn-fizyczny",
                            "10",
                            f"--sprawnosc-magazynu={value}",
                        ],
                        self.app_config,
                    )
                self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
