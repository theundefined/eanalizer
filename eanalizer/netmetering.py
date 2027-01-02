"""Rozliczenie opustu net-metering kaskadą stref."""

from typing import Dict, List


def settle_net_metering_zones(
    zones: List[str],
    pobor: Dict[str, float],
    oddanie: Dict[str, float],
    ratio: float,
) -> Dict[str, Dict[str, float]]:
    """
    Rozlicza kredyt (oddanie * ratio) strefa po strefie, w kolejności z listy
    (od najdroższej); nadwyżka przechodzi na kolejną, tańszą strefę.
    """
    result = {}
    rollover_credit = 0.0
    for zone in zones:
        magazyn_w_strefie = oddanie[zone] * ratio
        dostepny_kredyt = magazyn_w_strefie + rollover_credit
        result[zone] = {
            "magazyn_w_strefie": magazyn_w_strefie,
            "kredyt_z_poprzedniej": rollover_credit,
            "energia_do_oplacenia": max(0, pobor[zone] - dostepny_kredyt),
        }
        rollover_credit = max(0, dostepny_kredyt - pobor[zone])
        result[zone]["kredyt_koncowy"] = rollover_credit
    return result
