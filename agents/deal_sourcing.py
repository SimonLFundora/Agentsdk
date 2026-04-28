"""Agent deal sourcing Fundora — veille et analyse d'opportunités PME.

Architecture multi-agents parallèles :
  - sub_agent_screening  : filtrage initial des opportunités
  - sub_agent_financier  : analyse des métriques financières
  - sub_agent_conformite : vérification réglementaire AMF/RGPD
  - orchestrateur local  : synthèse des trois analyses
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import anthropic

from hooks.audit import AgentSession
from tools.supabase_tools import get_collectes_actives

logger = logging.getLogger("fundora.deal_sourcing")

AGENT_NAME = "deal_sourcing"
MODEL = "claude-opus-4-7"
MODEL_SUB = "claude-haiku-4-5"  # sous-agents légers

# ---------------------------------------------------------------------------
# Prompts des sous-agents
# ---------------------------------------------------------------------------

PROMPT_SCREENING = """Tu es un analyste de screening PME pour Fundora.
Évalue rapidement si une opportunité mérite une analyse approfondie.
Critères de base : secteur, taille, stade de développement, premiers indicateurs financiers.
Retourne un JSON : {"eligible": bool, "score_screening": 0-100, "points_forts": [], "points_faibles": [], "recommandation": ""}"""

PROMPT_FINANCIER = """Tu es un analyste financier senior spécialisé private equity PME françaises.
Analyse les métriques financières clés : revenus, EBITDA, croissance, valorisation, TRI projeté.
Identifie les risques financiers et le potentiel de rendement.
Retourne un JSON : {"score_financier": 0-100, "tri_projete_pct": float, "risques": [], "valorisation_juste": bool, "analyse": ""}"""

PROMPT_CONFORMITE = """Tu es un expert conformité réglementaire AMF/RGPD pour Fundora.
Vérifie la conformité d'une opportunité d'investissement : structure juridique, obligations AMF, risques réglementaires.
Retourne un JSON : {"conforme": bool, "score_conformite": 0-100, "blocages_reglementaires": [], "alertes": [], "recommandation_amf": ""}"""

PROMPT_ORCHESTRATEUR = """Tu es l'orchestrateur deal sourcing Fundora.
Synthétise les analyses de screening, financière et conformité pour produire une recommandation finale.
Ta recommandation doit être : "RETENIR" | "REJETER" | "DUE_DILIGENCE_APPROFONDIE"
Retourne le JSON structuré Fundora complet."""


def _run_sub_agent(
    sub_name: str,
    system_prompt: str,
    user_content: str,
    model: str = MODEL_SUB,
) -> dict[str, Any]:
    """Exécute un sous-agent indépendant."""
    client = anthropic.Anthropic()
    try:
        response = client.messages.create(
            model=model,
            max_tokens=1024,
            system=system_prompt,
            messages=[{"role": "user", "content": user_content}],
        )
        text = ""
        for block in response.content:
            if hasattr(block, "text"):
                text = block.text
                break

        try:
            clean = text.strip()
            if clean.startswith("```"):
                clean = clean.split("```")[1]
                if clean.startswith("json"):
                    clean = clean[4:]
            return {
                "sub_agent": sub_name,
                "success": True,
                "result": json.loads(clean),
                "tokens": response.usage.input_tokens + response.usage.output_tokens,
            }
        except (json.JSONDecodeError, IndexError):
            return {
                "sub_agent": sub_name,
                "success": True,
                "result": {"raw": text},
                "tokens": response.usage.input_tokens + response.usage.output_tokens,
            }
    except Exception as e:
        logger.error(f"Sous-agent {sub_name} erreur: {e}")
        return {"sub_agent": sub_name, "success": False, "result": {}, "tokens": 0, "error": str(e)}


def _run_parallel_sub_agents(opportunite: dict) -> dict[str, Any]:
    """Lance les 3 sous-agents en parallèle et collecte leurs résultats."""
    content = json.dumps(opportunite, ensure_ascii=False)

    tasks = [
        ("screening", PROMPT_SCREENING, f"Analyse cette opportunité PME pour screening initial:\n{content}"),
        ("financier", PROMPT_FINANCIER, f"Analyse financière de cette opportunité:\n{content}"),
        ("conformite", PROMPT_CONFORMITE, f"Analyse de conformité AMF/RGPD de cette opportunité:\n{content}"),
    ]

    results: dict[str, Any] = {}
    total_tokens = 0

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(_run_sub_agent, name, prompt, content_msg): name
            for name, prompt, content_msg in tasks
        }
        for future in as_completed(futures):
            res = future.result()
            sub_name = res["sub_agent"]
            results[sub_name] = res.get("result", {})
            total_tokens += res.get("tokens", 0)

    return {"analyses": results, "tokens_sous_agents": total_tokens}


def _synthesize_analyses(
    opportunite: dict,
    analyses: dict,
) -> dict[str, Any]:
    """Orchestrateur local : synthétise les 3 analyses en recommandation finale."""
    client = anthropic.Anthropic()

    synthesis_prompt = (
        f"Opportunité: {json.dumps(opportunite, ensure_ascii=False)}\n\n"
        f"Analyse screening: {json.dumps(analyses.get('screening', {}), ensure_ascii=False)}\n"
        f"Analyse financière: {json.dumps(analyses.get('financier', {}), ensure_ascii=False)}\n"
        f"Analyse conformité: {json.dumps(analyses.get('conformite', {}), ensure_ascii=False)}\n\n"
        f"Synthétise ces analyses et produis la recommandation finale Fundora en JSON structuré:\n"
        f"{{\n"
        f'  "recommandation": "RETENIR|REJETER|DUE_DILIGENCE_APPROFONDIE",\n'
        f'  "score_global": 0-100,\n'
        f'  "points_cles": [],\n'
        f'  "risques_majeurs": [],\n'
        f'  "prochaines_etapes": [],\n'
        f'  "resume_executif": ""\n'
        f"}}"
    )

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=2048,
            thinking={"type": "adaptive"},
            system=PROMPT_ORCHESTRATEUR,
            messages=[{"role": "user", "content": synthesis_prompt}],
        )
        text = ""
        for block in response.content:
            if hasattr(block, "text"):
                text = block.text
                break

        tokens = response.usage.input_tokens + response.usage.output_tokens

        try:
            clean = text.strip()
            if clean.startswith("```"):
                clean = clean.split("```")[1]
                if clean.startswith("json"):
                    clean = clean[4:]
            return {"synthese": json.loads(clean), "tokens": tokens}
        except (json.JSONDecodeError, IndexError):
            return {"synthese": {"raw": text}, "tokens": tokens}
    except Exception as e:
        logger.error(f"Erreur synthèse: {e}")
        return {"synthese": {"error": str(e)}, "tokens": 0}


def run_deal_sourcing(
    opportunites: list[dict[str, Any]],
    session_id: str | None = None,
) -> dict[str, Any]:
    """
    Lance le pipeline deal sourcing sur une liste d'opportunités PME.

    Args:
        opportunites: Liste de dicts décrivant chaque opportunité PME
                      (nom, secteur, revenus, ebitda, valorisation, etc.)
        session_id: ID de session pour le tracking

    Returns:
        Réponse standardisée Fundora JSON avec analyses et recommandations
    """
    with AgentSession(AGENT_NAME, session_id) as sess:
        try:
            results = []
            total_tokens = 0

            for opp in opportunites:
                logger.info(f"Analyse deal: {opp.get('nom', 'inconnu')}")

                # Phase 1 : 3 sous-agents en parallèle
                parallel_result = _run_parallel_sub_agents(opp)
                analyses = parallel_result["analyses"]
                total_tokens += parallel_result["tokens_sous_agents"]

                # Phase 2 : synthèse par l'orchestrateur
                synthesis_result = _synthesize_analyses(opp, analyses)
                total_tokens += synthesis_result["tokens"]

                results.append({
                    "opportunite": opp.get("nom", "inconnu"),
                    "analyses_detaillees": analyses,
                    "synthese": synthesis_result["synthese"],
                })

            sess.record(total_tokens // 2, total_tokens // 2, MODEL)

            return {
                "agent": AGENT_NAME,
                "status": "success",
                "data": {
                    "nb_opportunites_analysees": len(opportunites),
                    "resultats": results,
                    "retenues": [
                        r["opportunite"] for r in results
                        if r.get("synthese", {}).get("recommandation") in ("RETENIR", "DUE_DILIGENCE_APPROFONDIE")
                    ],
                },
                "tokens_used": total_tokens,
                "duration_ms": sess.duration_ms(),
                "error": None,
            }

        except Exception as e:
            logger.exception(f"Erreur deal sourcing: {e}")
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {},
                "tokens_used": 0,
                "duration_ms": sess.duration_ms(),
                "error": str(e),
            }
