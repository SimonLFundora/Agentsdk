"""Agent de qualification du profil investisseur Fundora."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import anthropic

from hooks.audit import AgentSession, log_kyc_access
from tools.scoring_tools import (
    calculer_score_profil,
    recommander_collectes,
    get_definition_classification,
)
from tools.supabase_tools import get_collectes_actives, update_score_profil

logger = logging.getLogger("fundora.qualification")

AGENT_NAME = "qualification"
MODEL = "claude-opus-4-7"

SYSTEM_PROMPT = """Tu es l'agent de qualification Fundora. Tu analyses les profils d'investisseurs pour les plateformes de private equity réglementées AMF.

Ta mission :
1. Analyser le profil financier fourni (revenus, patrimoine, horizon, tolérance au risque, expérience)
2. Valider la cohérence des données
3. Interpréter le score calculé et formuler des recommandations personnalisées
4. Présenter les collectes adaptées de façon pédagogique

Règles absolues :
- Ne jamais mentionner de chiffres PII en clair dans tes réponses
- Toujours justifier la classification AMF (CONSERVATEUR/EQUILIBRE/DYNAMIQUE/AGRESSIF)
- Signaler tout profil incohérent pour révision manuelle
- Répondre en JSON structuré selon le schéma Fundora

Format de réponse attendu (JSON) :
{
  "agent": "qualification",
  "status": "success|error|review_required",
  "data": {
    "score": 0-100,
    "classification": "...",
    "definition_classification": "...",
    "confiance": 0.0-1.0,
    "recommandations": [...],
    "collectes_recommandees": [...],
    "alertes": [...]
  },
  "tokens_used": 0,
  "duration_ms": 0,
  "error": null
}"""

TOOLS_DEFINITION = [
    {
        "name": "calculer_score_profil",
        "description": "Calcule le score de risque investisseur (0-100) et sa classification AMF.",
        "input_schema": {
            "type": "object",
            "properties": {
                "profil": {
                    "type": "object",
                    "description": "Profil investisseur avec age, revenus_annuels, patrimoine_financier, horizon_ans, perte_max_acceptable_pct, experience",
                    "properties": {
                        "age": {"type": "integer"},
                        "revenus_annuels": {"type": "number"},
                        "patrimoine_financier": {"type": "number"},
                        "horizon_ans": {"type": "integer"},
                        "perte_max_acceptable_pct": {"type": "number"},
                        "experience": {"type": "string"},
                    },
                }
            },
            "required": ["profil"],
        },
    },
    {
        "name": "recommander_collectes",
        "description": "Recommande les 3 meilleures collectes adaptées au profil de risque.",
        "input_schema": {
            "type": "object",
            "properties": {
                "classification": {
                    "type": "string",
                    "enum": ["CONSERVATEUR", "EQUILIBRE", "DYNAMIQUE", "AGRESSIF"],
                },
                "collectes_actives": {
                    "type": "array",
                    "items": {"type": "object"},
                },
            },
            "required": ["classification", "collectes_actives"],
        },
    },
    {
        "name": "get_collectes_actives",
        "description": "Récupère la liste des collectes actuellement disponibles sur la plateforme.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
]


def _execute_tool(tool_name: str, tool_input: dict) -> Any:
    if tool_name == "calculer_score_profil":
        return calculer_score_profil(tool_input["profil"])
    elif tool_name == "recommander_collectes":
        return recommander_collectes(
            tool_input["classification"],
            tool_input["collectes_actives"],
        )
    elif tool_name == "get_collectes_actives":
        return get_collectes_actives()
    else:
        return {"success": False, "error": f"Outil inconnu: {tool_name}"}


def run_qualification(
    user_id: str,
    profil: dict[str, Any],
    session_id: str | None = None,
) -> dict[str, Any]:
    """
    Lance le pipeline de qualification d'un profil investisseur.

    Args:
        user_id: Identifiant Fundora de l'investisseur
        profil: Données du profil (age, revenus, patrimoine, horizon, etc.)
        session_id: ID de session pour le tracking

    Returns:
        Réponse standardisée Fundora JSON
    """
    client = anthropic.Anthropic()

    with AgentSession(AGENT_NAME, session_id) as sess:
        try:
            log_kyc_access(user_id, "qualification_start", AGENT_NAME)

            user_message = (
                f"Qualifie ce profil investisseur Fundora.\n\n"
                f"Profil: {json.dumps(profil, ensure_ascii=False)}\n\n"
                f"Étapes requises:\n"
                f"1. Appelle calculer_score_profil avec ce profil\n"
                f"2. Appelle get_collectes_actives pour récupérer les opportunités\n"
                f"3. Appelle recommander_collectes avec la classification obtenue\n"
                f"4. Retourne le JSON structuré final avec score, classification, recommandations et collectes"
            )

            messages = [{"role": "user", "content": user_message}]

            total_input_tokens = 0
            total_output_tokens = 0
            score_result: dict = {}
            collectes_result: list = []

            # Agentic loop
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
                            # Cache intermediate results
                            if block.name == "calculer_score_profil":
                                score_result = result
                            elif block.name == "recommander_collectes":
                                collectes_result = result

                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps(result, ensure_ascii=False),
                            })

                    messages.append({"role": "assistant", "content": response.content})
                    messages.append({"role": "user", "content": tool_results})

                elif response.stop_reason == "end_turn":
                    # Extract final text response
                    final_text = ""
                    for block in response.content:
                        if hasattr(block, "text"):
                            final_text = block.text
                            break

                    # Try to parse JSON from response
                    try:
                        # Strip markdown code fences if present
                        clean = final_text.strip()
                        if clean.startswith("```"):
                            clean = clean.split("```")[1]
                            if clean.startswith("json"):
                                clean = clean[4:]
                        agent_data = json.loads(clean)
                        data_payload = agent_data.get("data", {})
                    except (json.JSONDecodeError, IndexError):
                        # Fallback: build from cached tool results
                        classification = score_result.get("classification", "EQUILIBRE")
                        data_payload = {
                            "score": score_result.get("score"),
                            "classification": classification,
                            "definition_classification": get_definition_classification(classification),
                            "confiance": score_result.get("confiance"),
                            "recommandations": [final_text] if final_text else [],
                            "collectes_recommandees": collectes_result,
                            "alertes": [],
                        }

                    # Update score in DB
                    if score_result.get("score") is not None:
                        update_score_profil(
                            user_id,
                            score_result["score"],
                            score_result.get("classification", "EQUILIBRE"),
                        )

                    log_kyc_access(user_id, "qualification_complete", AGENT_NAME)

                    cost_entry = sess.record(total_input_tokens, total_output_tokens, MODEL)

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
            logger.error(f"Erreur API Anthropic: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": f"API error: {str(e)}",
            }
        except Exception as e:
            logger.exception(f"Erreur qualification: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": str(e),
            }
