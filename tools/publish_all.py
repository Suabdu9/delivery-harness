"""Publish every product repository the harness built for a Sim Hours scenario
(not the offline test products) to GitHub, via common/publish.py."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import publish  # noqa: E402

PRODUCTS = {"larkspur-order-1": "Larkspur Pantry box desk app, built by delivery-harness",
            "halden-order-1": "Halden Trail returns desk app, built by delivery-harness",
            "check-order-1": "Factory contract check product, built by delivery-harness"}

for name, desc in PRODUCTS.items():
    d = ROOT / "repos" / name
    if d.exists():
        print(name, publish.publish(d, name, desc))
