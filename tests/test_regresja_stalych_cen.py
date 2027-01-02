"""
Regresja: taryfa z pliku użytkownika (stałe ceny) ma dawać wyniki IDENTYCZNE
jak przed wprowadzeniem taryf zależnych od daty. Wartości oczekiwane
(regresja_stalych_cen.json) zapisał kod z wersji 0.3.17; nie odświeżaj ich
przy zwykłych zmianach. Wyjątek: cena strefy i net-metering taryfy "Dziwna" -
dawny kod brał pierwszą z kilku cen strefy zamiast średniej ważonej. Zapis od nowa: python -m tests.test_regresja_stalych_cen
Porównanie jest dokładne co do bitu, a sum() sumuje inaczej od Pythona 3.12, więc
na starszych wersjach ostatnie cyfry mogą się różnić mimo poprawnego kodu.
"""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path

from eanalizer.core import (
    aggregate_daily_data,
    calculate_optimal_capacity,
    run_full_analysis,
    run_tariff_comparison,
)
from eanalizer.enea_tariffs import HouseholdTariffs
from eanalizer.models import EnergyData
from eanalizer.netbilling import settle_net_billing
from eanalizer.tariffs import TariffManager

EXPECTED_FILE = Path(__file__).with_name("regresja_stalych_cen.json")

# "Dziwna" ma strefę z różnymi cenami w dwóch wierszach i godziny bez strefy.
USER_TARIFFS_CSV = """\
tariff,zone_name,day_type,start_hour,end_hour,energy_price,dist_price,dist_fee
G11,stala,all,0,24,0.6119,0.3553,41.37
G12,nocna,all,22,6,0.4143,0.1656,46.11
G12,nocna,all,13,15,0.4143,0.1656,46.11
G12,dzienna,all,6,13,0.7108,0.3951,46.11
G12,dzienna,all,15,22,0.7108,0.3951,46.11
G12w,pozaszczytowa,weekday,0,6,0.4261,0.1533,55.03
G12w,szczytowa,weekday,6,21,0.8017,0.3857,55.03
G12w,pozaszczytowa,weekday,21,24,0.4261,0.1533,55.03
G12w,pozaszczytowa,weekend,0,24,0.4261,0.1533,55.03
Dziwna,tania,all,0,6,0.31,0.11,12.5
Dziwna,tania,all,6,9,0.37,0.13,12.5
Dziwna,droga,all,12,20,0.91,0.41,12.5
"""

SIMULATION_COLUMNS = [
    "pobor_z_sieci",
    "oddanie_do_sieci",
    "pobor_z_magazynu",
    "oddanie_do_magazynu",
    "stan_magazynu",
]


def synthetic_data():
    """
    Dane godzinowe 05.2024-08.2025: co szósty dzień i pierwsze dni miesiąca (w tym
    święta 1.01, 1.05, 1.11). Bez funkcji z libm, żeby wynik nie zależał od systemu.
    """
    records = []
    ts = datetime(2024, 5, 3)
    i = 0
    while ts < datetime(2025, 8, 20):
        if ts.day != 1 and ts.toordinal() % 6:
            ts += timedelta(days=1)
            continue
        h = ts.hour
        pobor = (120 + (i * 7919) % 701 + (500 if 17 <= h <= 21 else 0)) / 1000
        sun = max(0, 36 - (h - 12) ** 2) * (1 if 4 <= ts.month <= 9 else 0.25)
        oddanie = round(sun * ((i // 24 * 31) % 11) / 90, 3)
        po = round(pobor - oddanie, 3)
        records.append(EnergyData(ts, pobor, oddanie, max(po, 0.0), max(-po, 0.0)))
        ts += timedelta(hours=1)
        i += 1
    return records


def rce_prices(data):
    """Ceny od -0,1 do 0,8 zł/kWh, z kilkoma brakującymi godzinami."""
    return {
        d.timestamp: ((i * 104729) % 901 - 100) / 1000
        for i, d in enumerate(data)
        if i % 977
    }


RCEM_PRICES = {
    f"{m // 12}-{m % 12 + 1:02d}": (180 + (m * 37) % 290) / 1000
    for m in range(2024 * 12 + 4, 2025 * 12 + 7)  # bez 08.2025
}


def _simulation_hash(df):
    digest = hashlib.sha256()
    for row in df[["timestamp"] + SIMULATION_COLUMNS].itertuples(index=False):
        digest.update(
            "|".join([row[0].isoformat()] + [repr(float(v)) for v in row[1:]]).encode()
        )
    return digest.hexdigest()


def _net_billing_dict(summary):
    result = {k: v for k, v in summary.items() if k != "miesiace"}
    result["miesiace"] = summary["miesiace"].to_dict("records")
    return result


def compute_results(tariff_manager):
    data = synthetic_data()
    rce = rce_prices(data)
    results = {}
    for tariff in ["G11", "g12", "G12w", "Dziwna"]:
        for capacity in [0.0, 7.5]:
            for ratio in [None, 0.8, 0.7]:
                summary, df = run_full_analysis(
                    data, capacity, tariff_manager, tariff, ratio, 0.9
                )
                key = f"{tariff}/{capacity}/{ratio}"
                results[key] = {
                    "strefy": summary["strefy"],
                    "calkowity_koszt": summary["calkowity_koszt"],
                    "oplaty_stale": summary["oplaty_stale"],
                    "oszczednosc": summary["oszczednosc"],
                    "pobor_z_magazynu": summary["pobor_z_magazynu"],
                    "niewykorzystany_kredyt_koncowy": summary.get(
                        "niewykorzystany_kredyt_koncowy"
                    ),
                    "symulacja": _simulation_hash(df),
                }
                if ratio is None:
                    for wycena in ["rcem", "rce"]:
                        results[f"{key}/{wycena}"] = _net_billing_dict(
                            settle_net_billing(
                                df,
                                tariff_manager,
                                tariff,
                                rce,
                                RCEM_PRICES,
                                wycena,
                                fixed_fee=summary["oplaty_stale"],
                            )
                        )
        out = io.StringIO()
        with redirect_stdout(out):
            calculate_optimal_capacity(
                data, aggregate_daily_data(data), tariff_manager, tariff
            )
        results[f"{tariff}/pojemnosc"] = out.getvalue()
    for name, ratio, net_billing in [
        ("zwykle", None, None),
        ("net-metering", 0.8, None),
        (
            "net-billing",
            None,
            {"rce_prices": rce, "rcem_prices": RCEM_PRICES, "wycena": "rce"},
        ),
    ]:
        with redirect_stdout(io.StringIO()):
            results[f"porownanie/{name}"] = run_tariff_comparison(
                data, tariff_manager, 5.0, ratio, 0.9, net_billing=net_billing
            )
    return json.loads(json.dumps(results, default=float))


def user_tariffs_file(directory):
    path = Path(directory) / "tariffs.csv"
    path.write_text(USER_TARIFFS_CSV, encoding="utf-8")
    return path


class TestConstantPricesRegression(unittest.TestCase):
    maxDiff = 2000

    def _assert_unchanged(self, tariff_manager):
        expected = json.loads(EXPECTED_FILE.read_text(encoding="utf-8"))
        results = compute_results(tariff_manager)
        self.assertEqual(results.keys(), expected.keys())
        for key, value in expected.items():
            with self.subTest(key):
                self.assertEqual(results[key], value)

    def test_tariff_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._assert_unchanged(
                TariffManager(str(user_tariffs_file(tmp)), years=range(2024, 2026))
            )

    def test_user_file_next_to_builtin_tariffs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._assert_unchanged(
                HouseholdTariffs(user_tariffs_file(tmp), years=range(2024, 2026))
            )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        manager = TariffManager(
            os.fspath(user_tariffs_file(tmp)), years=range(2024, 2026)
        )
        EXPECTED_FILE.write_text(
            json.dumps(compute_results(manager), indent=1, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
