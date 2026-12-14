"""Stil-Regeln, die sich nur im Browser zeigen würden."""
import re
from pathlib import Path

PROJEKT = Path(__file__).resolve().parent.parent

# Quasar definiert diese Farbklassen mit !important. Neben einer dark:-Variante derselben
# Eigenschaft gewinnen sie immer – im Dark Mode bliebe die Fläche z.B. weiß.
QUASAR_IMPORTANT = {'bg-white': 'dark:bg-', 'bg-black': 'dark:bg-', 'text-white': 'dark:text-', 'text-black': 'dark:text-'}


def test_keine_quasar_farbklassen_neben_dark_varianten():
    funde = []
    for datei in PROJEKT.glob('*.py'):
        for nr, zeile in enumerate(datei.read_text(encoding='utf-8').splitlines(), 1):
            # jeder String-Literal einzeln: dort stehen die Klassen eines Elements
            for text in re.findall(r"'([^']*)'|\"([^\"]*)\"", zeile):
                text = text[0] or text[1]
                for klasse, dark_praefix in QUASAR_IMPORTANT.items():
                    if re.search(rf"(?<![\w:-]){klasse}(?![\w/\[-])", text) and dark_praefix in text:
                        funde.append(f"{datei.name}:{nr}: {klasse}")
    assert not funde, "Statt bg-white & Co. die Schreibweise bg-[#fff] nutzen:\n" + "\n".join(funde)
