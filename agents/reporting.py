"""Agent reporting hebdomadaire Fundora — KPIs, alertes et rapport équipe."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import anthropic

from hooks.audit import AgentSession
from tools.supabase_tools import get_kpis_semaine, get_collectes_actives
from tools.email_tools import send_rapport_equipe

logger = logging.getLogger("fundora.reporting")

AGENT_NAME = "reporting"
MODEL = "claude-opus-4-7"

SYSTEM_PROMPT = """Tu es l'agent de reporting Fundora. Tu génères des rapports hebdomadaires pour l'équipe de direction.

Tes missions :
1. Analyser les KPIs de la semaine (collectes, investisseurs, transactions)
2. Identifier les tendances et anomalies
3. Générer des alertes si des seuils critiques sont dépassés
4. Rédiger un rapport exécutif synthétique
5. Envoyer le rapport à l'équipe

KPIs surveillés :
- Montant total collecté vs objectif
- Nombre de nouveaux investisseurs (vs semaine précédente)
- Taux de conversion KYC (initié → validé)
- Collectes proches de leur objectif (> 80%)
- Collectes en retard (< 30% à 2 semaines de la fin)

Alertes critiques (escalade immédiate) :
- Collecte bloquée à 0% depuis 48h
- Taux d'échec KYC > 30%
- Transaction > 100 000€ sans validation manuelle

Réponds en JSON structuré Fundora avec le rapport complet."""

TOOLS_DEFINITION = [
    {
        "name": "get_kpis_semaine",
        "description": "Récupère les KPIs de la semaine courante depuis Supabase.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "get_collectes_actives",
        "description": "Récupère les collectes en cours pour analyser leur avancement.",
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "envoyer_rapport",
        "description": "Envoie le rapport hebdomadaire à l'équipe Fundora par email.",
        "input_schema": {
            "type": "object",
            "properties": {
                "destinataires": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Liste des emails destinataires",
                },
                "sujet": {"type": "string"},
                "html_rapport": {
                    "type": "string",
                    "description": "Contenu HTML du rapport",
                },
            },
            "required": ["destinataires", "sujet", "html_rapport"],
        },
    },
]


def _execute_tool(tool_name: str, tool_input: dict) -> Any:
    if tool_name == "get_kpis_semaine":
        return get_kpis_semaine()
    elif tool_name == "get_collectes_actives":
        return get_collectes_actives()
    elif tool_name == "envoyer_rapport":
        return send_rapport_equipe(
            tool_input["destinataires"],
            tool_input["sujet"],
            tool_input["html_rapport"],
        )
    else:
        return {"success": False, "error": f"Outil inconnu: {tool_name}"}


def run_reporting(
    destinataires: list[str],
    session_id: str | None = None,
    periode: str | None = None,
) -> dict[str, Any]:
    """
    Génère et envoie le rapport hebdomadaire Fundora.

    Args:
        destinataires: Emails de l'équipe à notifier
        session_id: ID de session pour le tracking
        periode: Période du rapport (ex: "2024-W15"), défaut = semaine courante

    Returns:
        Réponse standardisée Fundora JSON avec le rapport généré
    """
    client = anthropic.Anthropic()

    if not periode:
        now = datetime.now(timezone.utc)
        periode = f"{now.year}-W{now.isocalendar()[1]:02d}"

    with AgentSession(AGENT_NAME, session_id) as sess:
        try:
            user_message = (
                f"Génère le rapport hebdomadaire Fundora pour la période {periode}.\n\n"
                f"Destinataires: {', '.join(destinataires)}\n\n"
                f"Étapes requises :\n"
                f"1. get_kpis_semaine — récupérer les KPIs\n"
                f"2. get_collectes_actives — analyser l'état des collectes\n"
                f"3. Analyser les données, identifier alertes et tendances\n"
                f"4. envoyer_rapport — envoyer le rapport HTML à l'équipe\n\n"
                f"Le rapport doit inclure :\n"
                f"- Résumé exécutif (3-5 lignes)\n"
                f"- KPIs clés avec évolution\n"
                f"- Collectes en vedette (meilleures performances)\n"
                f"- Alertes et actions requises\n"
                f"- Recommandations pour la semaine suivante"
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
                        data_payload = agent_data.get("data", {"rapport": final_text})
                    except (json.JSONDecodeError, IndexError):
                        data_payload = {
                            "rapport": final_text,
                            "periode": periode,
                            "destinataires": destinataires,
                        }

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
                "error": "Stop reason inattendu",
            }

        except anthropic.APIError as e:
            logger.error(f"Erreur API reporting: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": f"API error: {str(e)}",
            }
        except Exception as e:
            logger.exception(f"Erreur reporting: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": str(e),
            }
