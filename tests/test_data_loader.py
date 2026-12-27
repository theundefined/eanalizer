import unittest
import os
import tempfile
from datetime import datetime

from eanalizer.data_loader import load_from_enea_csv, merge_energy_data
from eanalizer.models import EnergyData


def _rec(day, hour, pobor):
    return EnergyData(datetime(2024, 10, day, hour), pobor, 0.0, pobor, 0.0)


class TestDataLoader(unittest.TestCase):
    def test_load_invalid_csv_structure(self):
        """Testuje, czy loader pomija pliki CSV o nieprawidlowej strukturze zamiast rzucac bledem."""
        temp_path = ""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            f.write(
                "tariff,zone_name,day_type,start_hour,end_hour,price_per_kwh\nG11,stala,all,0,24,0.97\n"
            )
            temp_path = f.name

        try:
            results = load_from_enea_csv(temp_path)
            self.assertEqual(results, [])
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_load_valid_enea_csv(self):
        """Testuje wczytywanie prawidlowego pliku (fragmentu)."""
        test_file = "tests/test_data.csv"
        if os.path.exists(test_file):
            results = load_from_enea_csv(test_file)
            self.assertGreater(len(results), 0)

    def test_merge_counts_overlapping_hours_once(self):
        """Godzina obecna w dwóch plikach liczona jest raz, z późniejszego pliku."""
        old = [_rec(1, 0, 1.0), _rec(1, 1, 1.0)]
        new = [_rec(1, 1, 2.0), _rec(1, 2, 3.0)]
        merged, skipped, conflicts = merge_energy_data([new[1:], old, new[:1]])
        self.assertEqual([r.timestamp.hour for r in merged], [0, 1, 2])
        self.assertEqual([r.pobor for r in merged], [1.0, 2.0, 3.0])
        self.assertEqual((skipped, conflicts), (1, 1))

    def test_merge_keeps_repeated_hour_of_autumn_dst_day(self):
        """
        Doba zmiany czasu na zimowy ma dwie godziny 02:00. Powtórzenie w obrębie
        pliku to prawdziwe zużycie, a ten sam dzień w drugim pliku - już nie.
        """
        day = [_rec(27, 1, 0.1), _rec(27, 2, 0.2), _rec(27, 2, 0.3), _rec(27, 3, 0.4)]
        merged, skipped, conflicts = merge_energy_data([day, list(day)])
        self.assertEqual([r.pobor for r in merged], [0.1, 0.2, 0.3, 0.4])
        self.assertEqual((skipped, conflicts), (4, 0))


if __name__ == "__main__":
    unittest.main()
