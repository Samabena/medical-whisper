"""Information et consentement du patient en mode ambiant (OPS-25.1).

En mode ambiant, l'agent écoute la conversation médecin-patient : la voix du patient est
captée. Loi ivoirienne n° 2013-450 (données à caractère personnel) : le patient est informé
et son consentement est recueilli avant la session. La plateforme atteste ce recueil à la
création de la session ; Djeli trace la méthode, le moment et la version du texte lu.

Le texte est versionné : toute modification change `CONSENT_VERSION`, pour savoir quel texte
a été présenté à chaque session. À faire valider par le juriste avant le dépôt du dossier
ARTCI (le texte ci-dessous est une base de travail).
"""

from __future__ import annotations

from app.domain.value_objects import ConsentMethod, SessionMode

CONSENT_VERSION = "2026-12-fr-1"

CONSENT_TEXT_FR = (
    "Pendant cette consultation, votre médecin utilise un assistant vocal qui écoute la "
    "conversation pour remplir votre dossier médical. "
    "Votre voix n'est pas enregistrée : le son sert seulement à remplir le dossier, puis il est "
    "effacé à la fin de la consultation. Seul le dossier, vérifié par votre médecin, est conservé "
    "par l'établissement, comme d'habitude. "
    "Vous pouvez refuser : la consultation se déroulera normalement, sans l'assistant. "
    "Vous pouvez aussi demander à l'arrêter à tout moment. "
    "Ces informations vous sont données conformément à la loi n° 2013-450 relative à la "
    "protection des données à caractère personnel."
)

# Modes où la voix du patient est captée : consentement exigé.
MODES_AVEC_PATIENT = frozenset({SessionMode.AMBIANT})

METHODES = {
    ConsentMethod.ORAL: "Le médecin a lu le texte au patient, qui a accepté oralement.",
    ConsentMethod.ECRIT: "Le patient a signé un formulaire, conservé par l'établissement.",
    ConsentMethod.PLATEFORME: "Le patient a accepté dans le logiciel de la plateforme (admission, portail patient).",
}


def consent_info() -> dict:
    return {
        "version": CONSENT_VERSION,
        "langue": "fr",
        "texte": CONSENT_TEXT_FR,
        "modes_concernes": sorted(m.value for m in MODES_AVEC_PATIENT),
        "methodes": [{"id": m.value, "description": d} for m, d in METHODES.items()],
    }
