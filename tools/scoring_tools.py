"""Outils de calcul du score de profil investisseur."""

from __future__ import annotations

from typing import Any


EXPERIENCE_SCORES = {
    "debutant": 10,
    "intermediaire": 40,
    "experimente": 70,
    "professionnel": 100,
}

CLASSIFICATION_SEUILS = [
    (0, 30, "CONSERVATEUR"),
    (31, 50, "EQUILIBRE"),
    (51, 74, "DYNAMIQUE"),
    (75, 100, "AGRESSIF"),
]


def calculer_score_profil(profil: dict[str, Any]) -> dict[str, Any]:
    """
    Calcule un score de profil de risque (0-100) à partir du profil investisseur.

    Critères pondérés :
    - Horizon d'investissement (25%)
    - Tolérance à la perte (25%)
    - Revenus annuels (20%)
    - Patrimoine financier (15%)
    - Expérience d'investissement (15%)
    """
    try:
        age: int = int(profil.get("age", 35))
        revenus: float = float(profil.get("revenus_annuels", 0))
        patrimoine: float = float(profil.get("patrimoine_financier", 0))
        horizon: int = int(profil.get("horizon_ans", 5))
        perte_max: float = float(profil.get("perte_max_acceptable_pct", 10))
        experience: str = str(profil.get("experience", "debutant")).lower()
    except (TypeError, ValueError) as e:
        return {"success": False, "error": f"Données profil invalides: {e}", "score": None}

    # Score horizon (0-100) : 15 ans+ = 100, 1 an = 6
    score_horizon = min(100, max(0, int((horizon / 15) * 100)))

    # Score tolérance perte (0-100) : 50%+ = 100, 0% = 0
    score_perte = min(100, max(0, int((perte_max / 50) * 100)))

    # Score revenus (0-100) : 200k€+ = 100, 0€ = 0
    score_revenus = min(100, max(0, int((revenus / 200_000) * 100)))

    # Score patrimoine (0-100) : 500k€+ = 100, 0€ = 0
    score_patrimoine = min(100, max(0, int((patrimoine / 500_000) * 100)))

    # Score expérience
    score_experience = EXPERIENCE_SCORES.get(experience, 10)

    # Score global pondéré
    score = int(
        score_horizon * 0.25
        + score_perte * 0.25
        + score_revenus * 0.20
        + score_patrimoine * 0.15
        + score_experience * 0.15
    )
    score = max(0, min(100, score))

    # Classification
    classification = "CONSERVATEUR"
    for seuil_bas, seuil_haut, label in CLASSIFICATION_SEUILS:
        if seuil_bas <= score <= seuil_haut:
            classification = label
            break

    # Indice de confiance basé sur la complétude du profil
    champs_presents = sum(
        1 for k in ["age", "revenus_annuels", "patrimoine_financier", "horizon_ans",
                    "perte_max_acceptable_pct", "experience"]
        if profil.get(k) is not None
    )
    confiance = round(champs_presents / 6, 2)

    return {
        "success": True,
        "error": None,
        "score": score,
        "classification": classification,
        "confiance": confiance,
        "detail_scores": {
            "horizon": score_horizon,
            "tolerance_perte": score_perte,
            "revenus": score_revenus,
            "patrimoine": score_patrimoine,
            "experience": score_experience,
        },
    }


def recommander_collectes(
    classification: str, collectes_actives: list[dict]
) -> list[dict]:
    """Filtre et classe les collectes adaptées au profil de risque."""
    mapping_risque = {
        "CONSERVATEUR": ["CONSERVATEUR", "EQUILIBRE"],
        "EQUILIBRE": ["CONSERVATEUR", "EQUILIBRE", "DYNAMIQUE"],
        "DYNAMIQUE": ["EQUILIBRE", "DYNAMIQUE", "AGRESSIF"],
        "AGRESSIF": ["DYNAMIQUE", "AGRESSIF"],
    }
    niveaux_ok = mapping_risque.get(classification, ["EQUILIBRE"])

    compatibles = [
        c for c in collectes_actives
        if c.get("niveau_risque") in niveaux_ok
    ]

    # Trier par % de remplissage (priorité aux collectes bien financées)
    def taux_remplissage(c: dict) -> float:
        obj = c.get("objectif_eur", 1)
        collecte = c.get("montant_collecte_eur", 0)
        return collecte / obj if obj > 0 else 0

    compatibles.sort(key=taux_remplissage, reverse=True)
    return compatibles[:3]


def get_definition_classification(classification: str) -> str:
    """Retourne la définition textuelle d'une classification de risque."""
    definitions = {
        "CONSERVATEUR": (
            "Profil prudent : vous privilégiez la sécurité du capital. "
            "Horizon court à moyen terme (< 5 ans), tolérance aux pertes < 10%."
        ),
        "EQUILIBRE": (
            "Profil équilibré : vous acceptez un risque modéré pour de meilleures performances. "
            "Horizon moyen terme (5-8 ans), tolérance aux pertes 10-25%."
        ),
        "DYNAMIQUE": (
            "Profil dynamique : vous cherchez la performance avec une bonne tolérance au risque. "
            "Horizon long terme (8-12 ans), tolérance aux pertes 25-40%."
        ),
        "AGRESSIF": (
            "Profil agressif : vous visez la performance maximale sur le long terme. "
            "Horizon très long (> 12 ans), tolérance aux pertes > 40%."
        ),
    }
    return definitions.get(classification, "Classification inconnue")
