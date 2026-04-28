"""Outils CRUD Supabase pour les agents Fundora."""

from __future__ import annotations

import os
from typing import Any

_supabase_client = None


def _get_client():
    global _supabase_client
    if _supabase_client is None:
        try:
            from supabase import create_client
            url = os.environ["SUPABASE_URL"]
            key = os.environ["SUPABASE_KEY"]
            _supabase_client = create_client(url, key)
        except Exception:
            _supabase_client = None  # mode mock pour tests
    return _supabase_client


# ---------------------------------------------------------------------------
# Données mock pour les tests sans Supabase
# ---------------------------------------------------------------------------

_MOCK_INVESTISSEURS: dict[str, dict] = {
    "user-001": {
        "id": "user-001",
        "email": "alice@example.com",
        "nom": "D***",
        "prenom": "A***",
        "statut_kyc": "pending",
        "score_profil": None,
        "classification": None,
    }
}

_MOCK_COLLECTES = [
    {
        "id": "col-001",
        "nom": "Fonds IA Europe II",
        "description": "Fonds de capital-risque spécialisé IA & deep tech européen",
        "objectif_eur": 5_000_000,
        "montant_collecte_eur": 3_200_000,
        "statut": "active",
        "secteur": "IA",
        "niveau_risque": "DYNAMIQUE",
        "horizon_ans": 8,
        "ticket_minimum_eur": 500,
    },
    {
        "id": "col-002",
        "nom": "Cyber Resilience Fund I",
        "description": "PME cybersécurité françaises et européennes",
        "objectif_eur": 3_000_000,
        "montant_collecte_eur": 900_000,
        "statut": "active",
        "secteur": "Cybersécurité",
        "niveau_risque": "EQUILIBRE",
        "horizon_ans": 6,
        "ticket_minimum_eur": 100,
    },
    {
        "id": "col-003",
        "nom": "Health Tech Ventures",
        "description": "Medtech et biotech early-stage",
        "objectif_eur": 2_000_000,
        "montant_collecte_eur": 1_800_000,
        "statut": "active",
        "secteur": "Santé",
        "niveau_risque": "AGRESSIF",
        "horizon_ans": 10,
        "ticket_minimum_eur": 1000,
    },
]


def _error(msg: str) -> dict[str, Any]:
    return {"success": False, "error": msg, "data": None}


def _ok(data: Any) -> dict[str, Any]:
    return {"success": True, "error": None, "data": data}


# ---------------------------------------------------------------------------
# Outils publics
# ---------------------------------------------------------------------------


def get_investisseur(user_id: str) -> dict[str, Any]:
    """Récupère un investisseur par son ID (données non-sensibles)."""
    if not user_id or not isinstance(user_id, str):
        return _error("user_id invalide")

    client = _get_client()
    if client:
        try:
            res = client.table("investisseurs").select(
                "id,email,statut_kyc,score_profil,classification,created_at"
            ).eq("id", user_id).single().execute()
            return _ok(res.data)
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    if user_id in _MOCK_INVESTISSEURS:
        return _ok(_MOCK_INVESTISSEURS[user_id])
    return _error(f"Investisseur {user_id} introuvable")


def update_statut_kyc(user_id: str, statut: str) -> dict[str, Any]:
    """Met à jour le statut KYC d'un investisseur."""
    STATUTS_VALIDES = {"pending", "en_cours", "valide", "refuse"}
    if statut not in STATUTS_VALIDES:
        return _error(f"statut invalide — valeurs acceptées: {STATUTS_VALIDES}")
    if not user_id:
        return _error("user_id requis")

    client = _get_client()
    if client:
        try:
            res = client.table("investisseurs").update(
                {"statut_kyc": statut}
            ).eq("id", user_id).execute()
            return _ok(res.data)
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    if user_id in _MOCK_INVESTISSEURS:
        _MOCK_INVESTISSEURS[user_id]["statut_kyc"] = statut
        return _ok({"id": user_id, "statut_kyc": statut})
    return _error(f"Investisseur {user_id} introuvable")


def update_score_profil(
    user_id: str, score: int, classification: str
) -> dict[str, Any]:
    """Met à jour le score de risque et la classification d'un investisseur."""
    if not 0 <= score <= 100:
        return _error("score doit être entre 0 et 100")
    classifications = {"CONSERVATEUR", "EQUILIBRE", "DYNAMIQUE", "AGRESSIF"}
    if classification not in classifications:
        return _error(f"classification invalide — valeurs: {classifications}")

    client = _get_client()
    if client:
        try:
            res = client.table("investisseurs").update(
                {"score_profil": score, "classification": classification}
            ).eq("id", user_id).execute()
            return _ok(res.data)
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    if user_id in _MOCK_INVESTISSEURS:
        _MOCK_INVESTISSEURS[user_id].update(
            {"score_profil": score, "classification": classification}
        )
        return _ok({"id": user_id, "score_profil": score, "classification": classification})
    return _error(f"Investisseur {user_id} introuvable")


def get_collectes_actives() -> dict[str, Any]:
    """Retourne toutes les collectes avec statut 'active'."""
    client = _get_client()
    if client:
        try:
            res = client.table("collectes").select("*").eq("statut", "active").execute()
            return _ok(res.data)
        except Exception as e:
            return _error(f"Supabase error: {e}")

    return _ok([c for c in _MOCK_COLLECTES if c["statut"] == "active"])


def create_transaction(
    user_id: str, collecte_id: str, montant: float
) -> dict[str, Any]:
    """Crée une transaction d'investissement."""
    if not user_id or not collecte_id:
        return _error("user_id et collecte_id sont requis")
    if montant < 100:
        return _error("montant minimum: 100€")
    if montant > 1_000_000:
        return _error("montant maximum par transaction: 1 000 000€")

    client = _get_client()
    if client:
        try:
            import uuid
            res = client.table("transactions").insert({
                "id": str(uuid.uuid4()),
                "investisseur_id": user_id,
                "collecte_id": collecte_id,
                "montant_eur": montant,
                "statut": "pending",
            }).execute()
            return _ok(res.data)
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    import uuid
    tx = {
        "id": str(uuid.uuid4()),
        "investisseur_id": user_id,
        "collecte_id": collecte_id,
        "montant_eur": montant,
        "statut": "pending",
    }
    return _ok(tx)


def get_portefeuille(user_id: str) -> dict[str, Any]:
    """Retourne le portefeuille consolidé d'un investisseur."""
    if not user_id:
        return _error("user_id requis")

    client = _get_client()
    if client:
        try:
            res = client.table("transactions").select(
                "id,collecte_id,montant_eur,statut,created_at"
            ).eq("investisseur_id", user_id).eq("statut", "confirme").execute()
            transactions = res.data or []
            total = sum(t["montant_eur"] for t in transactions)
            return _ok({"user_id": user_id, "total_investi_eur": total, "transactions": transactions})
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    return _ok({
        "user_id": user_id,
        "total_investi_eur": 0,
        "transactions": [],
    })


def get_kpis_semaine() -> dict[str, Any]:
    """Retourne les KPIs de la semaine courante pour le reporting."""
    client = _get_client()
    if client:
        try:
            from datetime import datetime, timedelta
            une_semaine = (datetime.utcnow() - timedelta(days=7)).isoformat()

            tx_res = client.table("transactions").select(
                "montant_eur,created_at,statut"
            ).gte("created_at", une_semaine).execute()

            inv_res = client.table("investisseurs").select(
                "id,created_at"
            ).gte("created_at", une_semaine).execute()

            transactions = tx_res.data or []
            collecte_semaine = sum(
                t["montant_eur"] for t in transactions if t["statut"] == "confirme"
            )
            return _ok({
                "collecte_semaine_eur": collecte_semaine,
                "nouveaux_investisseurs": len(inv_res.data or []),
                "nb_transactions": len(transactions),
            })
        except Exception as e:
            return _error(f"Supabase error: {e}")

    # mode mock
    return _ok({
        "collecte_semaine_eur": 125_000,
        "nouveaux_investisseurs": 8,
        "nb_transactions": 12,
        "collectes_actives": _MOCK_COLLECTES,
    })
