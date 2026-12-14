"""Table de référence des alertes de cohérence (INNO-19.3, étape 1).

Bornes de PLAUSIBILITÉ (valeurs physiologiquement impossibles ou quasi impossibles chez
l'adulte comme chez l'enfant), pas des normes cliniques. Validation par le comité médical
(OPS-25.4, Admin → Comité médical) : 3 médecins approuvent la version en service, identifiée
par l'empreinte de ce contenu. Toute modification ici crée une nouvelle version à revalider ;
tant qu'elle ne l'est pas, chaque alerte porte `reference: "brouillon"`.

Les alertes ne modifient JAMAIS une valeur : elles sont annoncées pendant le récapitulatif,
puis marquées « confirmée » (le médecin a validé malgré l'alerte) ou « corrigée ».
"""

from __future__ import annotations

from dataclasses import dataclass

def reference_status() -> str:
    """« validee » si le comité médical a validé la version en service, sinon « brouillon »."""
    from app.application.committee import ALERTES, VALIDEE, statut_en_service

    return "validee" if statut_en_service(ALERTES) == VALIDEE else "brouillon"


@dataclass(frozen=True)
class Constante:
    code: str
    libelle: str
    motif: str          # regex sur « nom + label + description » normalisés du champ
    minimum: float
    maximum: float
    unite: str


CONSTANTES: tuple[Constante, ...] = (
    Constante("temperature", "température", r"\b(temperature|temp)\b", 30.0, 44.0, "°C"),
    Constante("tas", "tension systolique", r"\b(systol\w*|tas|pas)\b", 50, 280, "mmHg"),
    Constante("tad", "tension diastolique", r"\b(diastol\w*|tad|pad)\b", 20, 180, "mmHg"),
    Constante("fc", "fréquence cardiaque", r"\b(frequence cardiaque|pouls|fc|heart rate)\b", 20, 250, "/min"),
    Constante("fr", "fréquence respiratoire", r"\b(frequence respiratoire|fr|respiratory rate)\b", 4, 80, "/min"),
    Constante("spo2", "saturation en oxygène", r"\b(spo2|saturation)\b", 50, 100, "%"),
    Constante("poids", "poids", r"\b(poids|weight)\b", 0.3, 350, "kg"),
    Constante("taille", "taille", r"\b(taille|height)\b", 25, 250, "cm"),
    Constante("age", "âge", r"\b(age)\b", 0, 125, "ans"),
    Constante("glycemie", "glycémie", r"\b(glycemie|glucose)\b", 0.2, 6.0, "g/L"),
)

# Une tension dictée « 12/8 » ou « 120/80 » dans un seul champ.
TENSION = r"\b(tension|ta|pression arterielle|blood pressure)\b"

# Dates : la naissance et les dernières règles sont passées ; une consultation ou un examen
# ne sont pas dans le futur ; rien avant 1900.
DATES_PASSEES = r"\b(naissance|birth|ddr|dernieres regles|derniere regle)\b"
DATES_PAS_FUTURES = r"\b(date|consultation|examen|admission|visite)\b"
ANNEE_MIN = 1900

# --- Étape 2 : contradictions internes -------------------------------------------------
# Classe thérapeutique → molécules (DCI et noms commerciaux usuels en Côte d'Ivoire).
CLASSES: dict[str, tuple[str, ...]] = {
    "pénicillines": (
        "pénicilline", "penicilline", "amoxicilline", "ampicilline", "oxacilline",
        "cloxacilline", "benzathine", "extencilline", "augmentin", "clamoxyl",
    ),
    "sulfamides": (
        "sulfamide", "cotrimoxazole", "cotrimoxazol", "sulfaméthoxazole", "bactrim",
        "sulfadoxine", "fansidar",
    ),
    "AINS": (
        "ains", "anti-inflammatoire", "ibuprofène", "ibuprofene", "diclofénac", "diclofenac",
        "kétoprofène", "ketoprofene", "naproxène", "piroxicam", "aspirine",
        "acide acétylsalicylique", "voltarène", "advil",
    ),
    "quinine": ("quinine", "quinimax"),
}

# Nom commercial → DCI (repérage des doublons « Doliprane + paracétamol »).
DCI: dict[str, str] = {
    "doliprane": "paracétamol", "efferalgan": "paracétamol", "dafalgan": "paracétamol",
    "paracétamol": "paracétamol", "paracetamol": "paracétamol",
    "augmentin": "amoxicilline", "clamoxyl": "amoxicilline", "amoxicilline": "amoxicilline",
    "coartem": "artéméther-luméfantrine", "artéméther-luméfantrine": "artéméther-luméfantrine",
    "bactrim": "cotrimoxazole", "cotrimoxazole": "cotrimoxazole",
    "fansidar": "sulfadoxine-pyriméthamine", "sulfadoxine-pyriméthamine": "sulfadoxine-pyriméthamine",
    "flagyl": "métronidazole", "métronidazole": "métronidazole", "metronidazole": "métronidazole",
    "voltarène": "diclofénac", "diclofénac": "diclofénac", "diclofenac": "diclofénac",
    "advil": "ibuprofène", "ibuprofène": "ibuprofène", "ibuprofene": "ibuprofène",
    "quinimax": "quinine", "quinine": "quinine",
    "ciprofloxacine": "ciprofloxacine", "ceftriaxone": "ceftriaxone",
}

ALLERGIE = r"\b(allergi\w*)\b"
TRAITEMENT = r"\b(traitement|medicament|prescription|ordonnance|molecule|posologie|therapeutique)\b"
