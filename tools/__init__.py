"""Outils Fundora pour les agents IA."""

from .supabase_tools import (
    get_investisseur,
    update_statut_kyc,
    update_score_profil,
    get_collectes_actives,
    create_transaction,
    get_portefeuille,
    get_kpis_semaine,
)
from .email_tools import (
    send_confirmation_kyc,
    send_kyc_valide,
    send_kyc_document_manquant,
    send_rapport_equipe,
    send_alerte_escalade,
)
from .scoring_tools import (
    calculer_score_profil,
    recommander_collectes,
    get_definition_classification,
)
from .kyc_tools import (
    verifier_documents_presents,
    verifier_expiration_documents,
    valider_coherence_informations,
    generer_rapport_pre_amf,
)

__all__ = [
    "get_investisseur", "update_statut_kyc", "update_score_profil",
    "get_collectes_actives", "create_transaction", "get_portefeuille",
    "get_kpis_semaine", "send_confirmation_kyc", "send_kyc_valide",
    "send_kyc_document_manquant", "send_rapport_equipe", "send_alerte_escalade",
    "calculer_score_profil", "recommander_collectes", "get_definition_classification",
    "verifier_documents_presents", "verifier_expiration_documents",
    "valider_coherence_informations", "generer_rapport_pre_amf",
]
