"""Agent chatbot support 24/7 Fundora avec gestion de sessions multi-tours."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import anthropic

from hooks.audit import AgentSession, log_kyc_access
from tools.supabase_tools import get_investisseur, get_collectes_actives, get_portefeuille
from tools.email_tools import send_alerte_escalade

logger = logging.getLogger("fundora.chatbot")

AGENT_NAME = "chatbot"
MODEL = "claude-opus-4-7"

SYSTEM_PROMPT = """Tu es l'assistant support Fundora, disponible 24h/24 et 7j/7.

Fundora est une plateforme de private equity démocratisant l'accès aux PME françaises non cotées.
Tu aides les investisseurs avec :
- Questions sur leurs investissements et portefeuille
- Explications sur les collectes disponibles (SPV, rendement, durée, risque)
- Processus KYC et onboarding
- Questions réglementaires AMF (en termes simples)
- Problèmes techniques (escalade si nécessaire)

Règles :
- Toujours être pédagogique sur la finance privée
- Ne jamais conseiller de décisions d'investissement spécifiques (hors scope AMF)
- Escalader les réclamations et cas complexes
- Répondre en français, de façon claire et bienveillante
- Ne jamais révéler de données financières d'autres investisseurs

Vocabulaire Fundora :
- SPV = Special Purpose Vehicle (véhicule d'investissement dédié)
- Collecte = campagne de financement d'une PME
- Ticket minimum = montant minimal d'investissement
- Horizon = durée prévue de l'investissement
- TRI = Taux de Rendement Interne"""

TOOLS_DEFINITION = [
    {
        "name": "get_investisseur",
        "description": "Récupère les informations et statut KYC de l'investisseur.",
        "input_schema": {
            "type": "object",
            "properties": {"user_id": {"type": "string"}},
            "required": ["user_id"],
        },
    },
    {
        "name": "get_collectes_actives",
        "description": "Récupère les collectes en cours sur la plateforme.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "get_portefeuille",
        "description": "Récupère le portefeuille d'investissements de l'investisseur.",
        "input_schema": {
            "type": "object",
            "properties": {"user_id": {"type": "string"}},
            "required": ["user_id"],
        },
    },
    {
        "name": "escalader_support",
        "description": "Escalade un problème complexe ou une réclamation à l'équipe Fundora.",
        "input_schema": {
            "type": "object",
            "properties": {
                "user_id": {"type": "string"},
                "sujet": {"type": "string"},
                "message": {"type": "string"},
                "priorite": {
                    "type": "string",
                    "enum": ["normale", "urgente"],
                },
            },
            "required": ["user_id", "sujet", "message"],
        },
    },
]


# Session storage en mémoire (en production : Redis/Supabase)
_sessions: dict[str, list[dict]] = {}


def _get_session_messages(session_id: str) -> list[dict]:
    return _sessions.get(session_id, [])


def _save_session_messages(session_id: str, messages: list[dict]) -> None:
    # Garder les 20 derniers échanges pour éviter de dépasser le contexte
    _sessions[session_id] = messages[-40:]


def _execute_tool(tool_name: str, tool_input: dict, user_id: str) -> Any:
    if tool_name == "get_investisseur":
        return get_investisseur(tool_input.get("user_id", user_id))
    elif tool_name == "get_collectes_actives":
        return get_collectes_actives()
    elif tool_name == "get_portefeuille":
        return get_portefeuille(tool_input.get("user_id", user_id))
    elif tool_name == "escalader_support":
        result = send_alerte_escalade(
            "support@fundora.fr",
            tool_input.get("sujet", "Escalade support"),
            f"Investisseur {tool_input.get('user_id', user_id)} — {tool_input.get('message', '')}",
        )
        return {**result, "escalade_creee": result.get("success", False)}
    else:
        return {"success": False, "error": f"Outil inconnu: {tool_name}"}


def run_chatbot(
    user_id: str,
    message: str,
    session_id: str,
) -> dict[str, Any]:
    """
    Traite un message entrant et retourne la réponse du chatbot.
    Maintient l'historique de conversation par session_id.

    Args:
        user_id: Identifiant de l'investisseur
        message: Message de l'utilisateur
        session_id: ID de session pour la persistance multi-tour

    Returns:
        Réponse standardisée Fundora JSON avec la réponse textuelle
    """
    client = anthropic.Anthropic()

    with AgentSession(AGENT_NAME, session_id) as sess:
        try:
            # Charger l'historique existant
            history = _get_session_messages(session_id)
            history.append({"role": "user", "content": message})

            total_input_tokens = 0
            total_output_tokens = 0

            while True:
                response = client.messages.create(
                    model=MODEL,
                    max_tokens=2048,
                    thinking={"type": "adaptive"},
                    system=SYSTEM_PROMPT,
                    tools=TOOLS_DEFINITION,
                    messages=history,
                )

                total_input_tokens += response.usage.input_tokens
                total_output_tokens += response.usage.output_tokens

                if response.stop_reason == "tool_use":
                    tool_results = []
                    for block in response.content:
                        if block.type == "tool_use":
                            result = _execute_tool(block.name, block.input, user_id)
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps(result, ensure_ascii=False),
                            })

                    history.append({"role": "assistant", "content": response.content})
                    history.append({"role": "user", "content": tool_results})

                elif response.stop_reason == "end_turn":
                    final_text = ""
                    for block in response.content:
                        if hasattr(block, "text"):
                            final_text = block.text
                            break

                    # Persister l'historique avec la réponse
                    history.append({"role": "assistant", "content": final_text})
                    _save_session_messages(session_id, history)

                    sess.record(total_input_tokens, total_output_tokens, MODEL)

                    return {
                        "agent": AGENT_NAME,
                        "status": "success",
                        "data": {
                            "reponse": final_text,
                            "session_id": session_id,
                            "tour": len([m for m in history if m["role"] == "user"]),
                        },
                        "tokens_used": total_input_tokens + total_output_tokens,
                        "duration_ms": sess.duration_ms(),
                        "error": None,
                    }

                else:
                    break

            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {"session_id": session_id},
                "tokens_used": total_input_tokens + total_output_tokens,
                "duration_ms": sess.duration_ms(),
                "error": "Réponse inattendue du modèle",
            }

        except anthropic.APIError as e:
            logger.error(f"Erreur API chatbot: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {"session_id": session_id},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": f"API error: {str(e)}",
            }
        except Exception as e:
            logger.exception(f"Erreur chatbot: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {"session_id": session_id},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": str(e),
            }


def clear_session(session_id: str) -> None:
    """Supprime l'historique d'une session chatbot."""
    _sessions.pop(session_id, None)
