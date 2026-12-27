import pandas as pd
from datetime import datetime
from typing import Dict, List, Tuple
from .models import EnergyData
import io


def load_from_enea_csv(file_path: str) -> List[EnergyData]:
    """Wczytuje i parsuje dane z pliku CSV od Enei, uprzednio czyszcząc go z bajtów zerowych."""
    try:
        with open(file_path, "r", encoding="utf-8-sig") as f:
            file_content = f.read()

        cleaned_content = file_content.replace("\0", "")
        file_like_object = io.StringIO(cleaned_content)

        # Definiujemy nazwy wszystkich interesujących nas kolumn
        pobor_przed_col = "Wolumen energii elektrycznej pobranej z sieci przed bilansowaniem godzinowym"
        oddanie_przed_col = "Wolumen energii elektrycznej oddanej do sieci przed bilansowaniem godzinowym"
        pobor_po_col = (
            "Wolumen energii elektrycznej pobranej z sieci po bilansowaniu godzinowym"
        )
        oddanie_po_col = (
            "Wolumen energii elektrycznej oddanej do sieci po bilansowaniu godzinowym"
        )

        df = pd.read_csv(
            file_like_object,
            delimiter=";",
            dtype={
                "Data": str,
                pobor_przed_col: str,
                oddanie_przed_col: str,
                pobor_po_col: str,
                oddanie_po_col: str,
            },
        )

        if "Data" not in df.columns:
            print(f"Pominięto plik (nieprawidłowy format Enea CSV): {file_path}")
            return []

        df.rename(
            columns={
                "Data": "timestamp",
                pobor_przed_col: "pobor_przed",
                oddanie_przed_col: "oddanie_przed",
                pobor_po_col: "pobor",
                oddanie_po_col: "oddanie",
            },
            inplace=True,
        )

        # --- Ręczne czyszczenie i konwersja ---
        df["timestamp"] = df["timestamp"].str.replace("=", "").str.replace('"', "")
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce").dt.floor("h")

        for col in ["pobor_przed", "oddanie_przed", "pobor", "oddanie"]:
            df[col] = pd.to_numeric(df[col].str.replace(",", "."), errors="coerce")

        df.dropna(
            subset=["timestamp", "pobor_przed", "oddanie_przed", "pobor", "oddanie"],
            inplace=True,
        )

        energy_data_list = [
            EnergyData(
                timestamp=row.timestamp,
                pobor_przed=row.pobor_przed,
                oddanie_przed=row.oddanie_przed,
                pobor=row.pobor,
                oddanie=row.oddanie,
            )
            for row in df.itertuples()
        ]

        print(
            f"Pomyślnie wczytano {len(energy_data_list)} rekordów z pliku: {file_path}"
        )
        return energy_data_list

    except FileNotFoundError:
        print(f"Błąd: Plik nie został znaleziony: {file_path}")
        return []
    except Exception as e:
        print(f"Wystąpił nieoczekiwany błąd podczas wczytywania pliku: {e}")
        return []


def merge_energy_data(
    files: List[List[EnergyData]],
) -> Tuple[List[EnergyData], int, int]:
    """
    Łączy rekordy z wielu plików w jedną listę posortowaną po czasie. Godzina
    obecna w kilku plikach liczona jest raz - wygrywa plik późniejszy na liście.
    Powtórzenia godziny w obrębie jednego pliku zostają (doba zmiany czasu na
    zimowy ma dwie godziny 02:00, obie z własnym zużyciem).

    Zwraca (rekordy, liczba pominiętych rekordów, liczba godzin, dla których
    pliki podają różne wartości).
    """
    merged: Dict[datetime, List[EnergyData]] = {}
    skipped = 0
    conflicts = set()
    for records in files:
        by_hour: Dict[datetime, List[EnergyData]] = {}
        for record in records:
            by_hour.setdefault(record.timestamp, []).append(record)
        for ts, group in by_hour.items():
            previous = merged.get(ts)
            if previous is not None:
                skipped += len(previous)
                if previous != group:
                    conflicts.add(ts)
            merged[ts] = group
    result = [record for ts in sorted(merged) for record in merged[ts]]
    return result, skipped, len(conflicts)
