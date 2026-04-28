"""Agent KYC multi-étapes Fundora — onboarding et validation AMF."""

from __future__ import annotations

import json
import logging
from typing import Any

import anthropic

from hooks.audit import AgentSession, log_kyc_access
from tools.kyc_tools import (
    verifier_documents_presents,
    verifier_expiration_documents,
    valider_coherence_informations,
    generer_rapport_pre_amf,
)
from tools.supabase_tools import get_investisseur, update_statut_kyc
from tools.email_tools import (
    send_confirmation_kyc,
    send_kyc_valide,
    send_kyc_document_manquant,
    send_alerte_escalade,
)

logger = logging.getLogger("fundora.kyc")

AGENT_NAME = "kyc"
MODEL = "claude-opus-4-7"

SYSTEM_PROMPT = """Tu es l'agent KYC Fundora. Tu gères la vérification d'identité et de conformité AMF des investisseurs.

Ta mission :
1. Vérifier que tous les documents obligatoires sont présents et non expirés
2. Valider la cohérence des informations déclarées
3. Générer le rapport pré-AMF
4. Mettre à jour le statut KYC dans la base de données
5. Envoyer les notifications appropriées par email

Statuts KYC possibles :
- "en_cours" : dossier initié, documents manquants
- "documents_manquants" : relance envoyée
- "en_verification" : dossier complet, en cours d'analyse
- "valide" : KYC approuvé
- "rejete" : KYC refusé (incohérence majeure)

Règles RGPD absolues :
- Ne jamais logger de données PII en clair
- Utiliser uniquement les hash d'identifiants dans les rapports
- Escalader immédiatement tout cas suspect (fraude, usurpation d'identité)

Réponds toujours en JSON structuré Fundora."""

TOOLS_DEFINITION = [
    {
        "name": "verifier_documents_presents",
        "description": "Vérifie quels documents KYC obligatoires sont présents ou manquants.",
        "input_schema": {
            "type": "object",
            "properties": {
                "documents_fournis": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string"},
                            "date_upload": {"type": "string"},
                        },
                    },
                    "description": "Liste des documents avec type et date_upload",
                }
            },
            "required": ["documents_fournis"],
        },
    },
    {
        "name": "verifier_expiration_documents",
        "description": "Vérifie si des documents sont expirés ou proches de l'expiration (> 90 jours).",
        "input_schema": {
            "type": "object",
            "properties": {
                "documents": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Liste des documents à vérifier",
                }
            },
            "required": ["documents"],
        },
    },
    {
        "name": "valider_coherence_informations",
        "description": "Valide la cohérence logique des informations déclarées (âge, revenus, patrimoine).",
        "input_schema": {
            "type": "object",
            "properties": {
                "profil": {
                    "type": "object",
                    "description": "Profil investisseur avec age, revenus_annuels, patrimoine_financier, horizon_ans, perte_max_acceptable_pct",
                }
            },
            "required": ["profil"],
        },
    },
    {
        "name": "generer_rapport_pre_amf",
        "description": "Génère le rapport de conformité pré-AMF (user_id hashé, sans PII).",
        "input_schema": {
            "type": "object",
            "properties": {
                "user_id": {"type": "string"},
                "documents": {"type": "array", "items": {"type": "object"}},
                "coherence": {"type": "object"},
                "documents_check": {"type": "object"},
            },
            "required": ["user_id", "documents", "coherence", "documents_check"],
        },
    },
    {
        "name": "update_statut_kyc",
        "description": "Met à jour le statut KYC de l'investisseur dans Supabase.",
        "input_schema": {
            "type": "object",
            "properties": {
                "user_id": {"type": "string"},
                "statut": {
                    "type": "string",
                    "enum": ["en_cours", "documents_manquants", "en_verification", "valide", "rejete"],
                },
            },
            "required": ["user_id", "statut"],
        },
    },
    {
        "name": "send_kyc_notification",
        "description": "Envoie une notification email KYC à l'investisseur.",
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["confirmation", "valide", "document_manquant", "escalade"],
                },
                "to_email": {"type": "string"},
                "prenom": {"type": "string"},
                "documents_manquants": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Requis si type=document_manquant",
                },
                "message_escalade": {
                    "type": "string",
                    "description": "Requis si type=escalade",
                },
            },
            "required": ["type", "to_email", "prenom"],
        },
    },
]


def _execute_tool(tool_name: str, tool_input: dict) -> Any:
    if tool_name == "verifier_documents_presents":
        return verifier_documents_presents(tool_input["documents_fournis"])
    elif tool_name == "verifier_expiration_documents":
        return verifier_expiration_documents(tool_input["documents"])
    elif tool_name == "valider_coherence_informations":
        return valider_coherence_informations(tool_input["profil"])
    elif tool_name == "generer_rapport_pre_amf":
        return generer_rapport_pre_amf(
            tool_input["user_id"],
            tool_input["documents"],
            tool_input["coherence"],
            tool_input["documents_check"],
        )
    elif tool_name == "update_statut_kyc":
        return update_statut_kyc(tool_input["user_id"], tool_input["statut"])
    elif tool_name == "send_kyc_notification":
        notif_type = tool_input["type"]
        to_email = tool_input["to_email"]
        prenom = tool_input["prenom"]
        if notif_type == "confirmation":
            return send_confirmation_kyc(to_email, prenom)
        elif notif_type == "valide":
            return send_kyc_valide(to_email, prenom)
        elif notif_type == "document_manquant":
            return send_kyc_document_manquant(
                to_email, prenom, tool_input.get("documents_manquants", [])
            )
        elif notif_type == "escalade":
            return send_alerte_escalade(
                to_email,
                f"KYC — Escalade requise pour {prenom}",
                tool_input.get("message_escalade", "Vérification manuelle requise"),
            )
        return {"success": False, "error": f"Type notification inconnu: {notif_type}"}
    else:
        return {"success": False, "error": f"Outil inconnu: {tool_name}"}


def run_kyc(
    user_id: str,
    documents: list[dict],
    profil: dict[str, Any],
    session_id: str | None = None,
) -> dict[str, Any]:
    """
    Lance le pipeline KYC complet pour un investisseur.

    Args:
        user_id: Identifiant de l'investisseur
        documents: Liste des documents fournis (type, date_upload)
        profil: Profil investisseur pour validation cohérence
        session_id: ID de session pour le tracking

    Returns:
        Réponse standardisée Fundora JSON avec statut KYC et rapport
    """
    client = anthropic.Anthropic()

    with AgentSession(AGENT_NAME, session_id) as sess:
        try:
            log_kyc_access(user_id, "kyc_pipeline_start", AGENT_NAME)

            # Fetch investor email/prenom for notifications
            investisseur_data = get_investisseur(user_id)
            email = ""
            prenom = "Investisseur"
            if investisseur_data.get("success") and investisseur_data.get("data"):
                inv = investisseur_data["data"]
                email = inv.get("email", "")
                prenom = inv.get("prenom", "Investisseur")

            user_message = (
                f"Lance le pipeline KYC complet pour l'investisseur ID: {user_id}\n\n"
                f"Documents fournis: {json.dumps(documents, ensure_ascii=False)}\n"
                f"Profil: {json.dumps(profil, ensure_ascii=False)}\n"
                f"Email: {email} | Prénom: {prenom}\n\n"
                f"Étapes requises (dans l'ordre) :\n"
                f"1. verifier_documents_presents — vérifier les documents obligatoires\n"
                f"2. verifier_expiration_documents — vérifier les dates\n"
                f"3. valider_coherence_informations — valider la cohérence du profil\n"
                f"4. generer_rapport_pre_amf — générer le rapport de conformité\n"
                f"5. update_statut_kyc — mettre à jour le statut\n"
                f"6. send_kyc_notification — envoyer la notification appropriée\n\n"
                f"Retourne le JSON structuré final avec statut, rapport, et actions effectuées."
            )

            messages = [{"role": "user", "content": user_message}]

            total_input_tokens = 0
            total_output_tokens = 0

            while True:
                response = client.messages.create(
                    model=MODEL,
                    max_tokens=4096,
                    thinking={"type": "adaptive"},
                    system=SYSTEM_PROMPT,
                    tools=TOOLS_DEFINITION,
                    messages=messages,
                )

                total_input_tokens += response.usage.input_tokens
                total_output_tokens += response.usage.output_tokens

                if response.stop_reason == "tool_use":
                    tool_results = []
                    for block in response.content:
                        if block.type == "tool_use":
                            result = _execute_tool(block.name, block.input)
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps(result, ensure_ascii=False),
                            })

                    messages.append({"role": "assistant", "content": response.content})
                    messages.append({"role": "user", "content": tool_results})

                elif response.stop_reason == "end_turn":
                    final_text = ""
                    for block in response.content:
                        if hasattr(block, "text"):
                            final_text = block.text
                            break

                    try:
                        clean = final_text.strip()
                        if clean.startswith("```"):
                            clean = clean.split("```")[1]
                            if clean.startswith("json"):
                                clean = clean[4:]
                        agent_data = json.loads(clean)
                        data_payload = agent_data.get("data", {"resume": final_text})
                    except (json.JSONDecodeError, IndexError):
                        data_payload = {"resume": final_text}

                    log_kyc_access(user_id, "kyc_pipeline_complete", AGENT_NAME)
                    sess.record(total_input_tokens, total_output_tokens, MODEL)

                    return {
                        "agent": AGENT_NAME,
                        "status": "success",
                        "data": data_payload,
                        "tokens_used": total_input_tokens + total_output_tokens,
                        "duration_ms": sess.duration_ms(),
                        "error": None,
                    }

                else:
                    break

            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": total_input_tokens + total_output_tokens,
                "duration_ms": sess.duration_ms(),
                "error": f"Stop reason inattendu: {response.stop_reason}",
            }

        except anthropic.APIError as e:
            logger.error(f"Erreur API KYC: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": f"API error: {str(e)}",
            }
        except Exception as e:
            logger.exception(f"Erreur KYC: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": str(e),
            }
