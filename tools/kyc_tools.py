"""Outils de vérification KYC pour les agents Fundora."""

from __future__ import annotations

import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any


logger = logging.getLogger("fundora.kyc")

DOCUMENTS_REQUIS = ["cni_passeport", "justificatif_domicile"]
DOCUMENTS_OPTIONNELS = ["bulletin_salaire", "avis_imposition"]

EXPIRATION_SEUIL_JOURS = 90  # alerte si document > 3 mois


def _mask_pii(value: str) -> str:
    """Masque une valeur PII pour les logs."""
    if not value:
        return "***"
    return value[:2] + "*" * (len(value) - 2)


def _hash_document_id(doc_id: str) -> str:
    """Hash un identifiant de document pour les logs d'audit."""
    return hashlib.sha256(doc_id.encode()).hexdigest()[:16]


def verifier_documents_presents(
    documents_fournis: list[dict],
) -> dict[str, Any]:
    """
    Vérifie quels documents obligatoires sont présents ou manquants.

    documents_fournis: liste de dicts avec clés 'type', 'date_upload'
    """
    types_fournis = {d.get("type", "").lower() for d in documents_fournis}

    manquants = [d for d in DOCUMENTS_REQUIS if d not in types_fournis]
    presents = [d for d in DOCUMENTS_REQUIS if d in types_fournis]

    complet = len(manquants) == 0

    return {
        "success": True,
        "complet": complet,
        "documents_presents": presents,
        "documents_manquants": manquants,
        "documents_optionnels_manquants": [
            d for d in DOCUMENTS_OPTIONNELS if d not in types_fournis
        ],
    }


def verifier_expiration_documents(
    documents: list[dict],
) -> dict[str, Any]:
    """
    Vérifie si des documents sont expirés ou proches de l'expiration.
    Alerte si date_upload > 3 mois.
    """
    now = datetime.now(timezone.utc)
    seuil = now - timedelta(days=EXPIRATION_SEUIL_JOURS)

    expires = []
    for doc in documents:
        doc_type = doc.get("type", "inconnu")
        date_str = doc.get("date_upload") or doc.get("date_expiration")
        if not date_str:
            continue

        try:
            if isinstance(date_str, str):
                date_doc = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            else:
                date_doc = date_str
            if date_doc < seuil:
                expires.append({
                    "type": doc_type,
                    "date_upload": date_str,
                    "jours_ecoules": (now - date_doc).days,
                })
                # Log d'audit — sans données PII
                logger.warning(
                    "Document expiré détecté",
                    extra={"doc_type": doc_type, "jours": (now - date_doc).days},
                )
        except ValueError:
            logger.error(f"Format de date invalide pour doc type={doc_type}")
            continue

    return {
        "success": True,
        "documents_expires": expires,
        "alerte": len(expires) > 0,
    }


def valider_coherence_informations(profil: dict[str, Any]) -> dict[str, Any]:
    """
    Vérifie la cohérence logique des informations déclarées.
    Ne stocke pas de données PII — travaille uniquement sur les métriques.
    """
    erreurs = []
    avertissements = []

    # Cohérence âge
    age = profil.get("age")
    if age is not None:
        try:
            age = int(age)
            if age < 18:
                erreurs.append("L'investisseur doit avoir au moins 18 ans")
            elif age > 100:
                erreurs.append("Âge incohérent (> 100 ans)")
            elif age > 75:
                avertissements.append("Vérification renforcée recommandée pour les investisseurs âgés")
        except (TypeError, ValueError):
            erreurs.append("Âge invalide")

    # Cohérence revenus / patrimoine
    revenus = profil.get("revenus_annuels", 0)
    patrimoine = profil.get("patrimoine_financier", 0)
    try:
        revenus = float(revenus or 0)
        patrimoine = float(patrimoine or 0)
        if patrimoine > revenus * 50 and revenus > 0:
            avertissements.append(
                "Patrimoine très élevé par rapport aux revenus — vérification recommandée"
            )
    except (TypeError, ValueError):
        erreurs.append("Revenus ou patrimoine invalides")

    # Cohérence horizon / tolérance perte
    horizon = profil.get("horizon_ans", 5)
    perte = profil.get("perte_max_acceptable_pct", 0)
    try:
        horizon = int(horizon or 0)
        perte = float(perte or 0)
        if horizon < 3 and perte > 30:
            avertissements.append(
                "Tolérance aux pertes élevée avec horizon court — profil incohérent"
            )
    except (TypeError, ValueError):
        pass

    return {
        "success": True,
        "coherent": len(erreurs) == 0,
        "erreurs": erreurs,
        "avertissements": avertissements,
    }


def generer_rapport_pre_amf(
    user_id: str,
    documents: list[dict],
    coherence: dict,
    documents_check: dict,
) -> dict[str, Any]:
    """
    Génère un rapport de compliance pré-AMF (sans données PII).
    L'ID utilisateur est hashé dans le rapport.
    """
    user_id_hash = _hash_document_id(user_id)
    timestamp = datetime.now(timezone.utc).isoformat()

    statut_global = "CONFORME"
    blocages = []

    if not documents_check.get("complet"):
        statut_global = "INCOMPLET"
        blocages.extend([
            f"Document manquant: {d}"
            for d in documents_check.get("documents_manquants", [])
        ])

    if not coherence.get("coherent"):
        statut_global = "BLOQUE"
        blocages.extend(coherence.get("erreurs", []))

    expiration = verifier_expiration_documents(documents)
    if expiration.get("alerte"):
        if statut_global == "CONFORME":
            statut_global = "ATTENTION"
        blocages.append(
            f"{len(expiration['documents_expires'])} document(s) expiré(s)"
        )

    rapport = {
        "reference": f"KYC-{user_id_hash}-{timestamp[:10]}",
        "timestamp": timestamp,
        "statut": statut_global,
        "blocages": blocages,
        "avertissements": coherence.get("avertissements", []),
        "documents_valides": documents_check.get("documents_presents", []),
        "documents_manquants": documents_check.get("documents_manquants", []),
        "conformite_amf": statut_global == "CONFORME",
    }

    # Log d'audit
    audit_path = os.environ.get("AUDIT_LOG_PATH", "./logs/audit_kyc.log")
    os.makedirs(os.path.dirname(audit_path) if "/" in audit_path else ".", exist_ok=True)
    try:
        with open(audit_path, "a") as f:
            import json
            f.write(json.dumps({
                "event": "rapport_pre_amf_genere",
                "user_hash": user_id_hash,
                "statut": statut_global,
                "timestamp": timestamp,
            }) + "\n")
    except OSError:
        pass

    return {"success": True, "rapport": rapport}
