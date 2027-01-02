from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class EnergyData:
    timestamp: datetime
    pobor_przed: float  # Energia pobrana przed bilansowaniem
    oddanie_przed: float  # Energia oddana przed bilansowaniem
    pobor: float  # Energia pobrana po bilansowaniu (netto)
    oddanie: float  # Energia oddana po bilansowaniu (netto)


@dataclass
class SimulationResult:
    timestamp: datetime
    pobor_z_sieci: float
    oddanie_do_sieci: float
    pobor_z_magazynu: float
    oddanie_do_magazynu: float
    stan_magazynu: float
    # Ceny brutto tej godziny (zł/kWh) - jedyne źródło cen dla dalszych rozliczeń.
    energy_price: float = 0.0
    dist_price: float = 0.0


@dataclass
class ConsumptionPricing:
    """Wycena poboru godzina po godzinie (listy równoległe do danych wejściowych)."""

    zones: List[Optional[str]]
    energy_prices: List[float]
    dist_prices: List[float]
    fixed_fee: float
    # False: cena strefy to cena z taryfy; True: ceny zmieniały się w czasie,
    # więc cena strefy to średnia ważona poborem.
    average_zone_prices: bool = False
    # Okresy cenowe objęte analizą (patrz EneaTariffs.price_consumption).
    periods: List[Dict[str, Any]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
