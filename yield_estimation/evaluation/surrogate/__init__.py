"""Historical import/CLI location; implementation lives in research.surrogate.

Production evaluation never imports this package. Prediction remains internal research.
"""
from pathlib import Path
__path__.append(str(Path(__file__).resolve().parents[3]/'research/surrogate'))
