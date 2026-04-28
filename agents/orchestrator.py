"""Orchestrateur maître Fundora — route les événements webhook vers les agents spécialisés."""

from __future__ import annotations

import json
import logging
import time
import uuid
from enum import Enum
from typing import Any

from hooks.audit import AgentSession, post_tool_use_hook
from agents.qualification import run_qualification
from agents.kyc import run_kyc
from agents.chatbot import run_chatbot
from agents.deal_sourcing import run_deal_sourcing
from agents.reporting import run_reporting

logger = logging.getLogger("fundora.orchestrator")

AGENT_NAME = "orchestrator"


class EventType(str, Enum):
    NEW_USER = "new_user"
    DOCUMENT_UPLOAD = "document_upload"
    SUPPORT_MESSAGE = "support_message"
    DEAL_ANALYSIS = "deal_analysis"
    WEEKLY_REPORT = "weekly_report"
    PROFILE_UPDATE = "profile_update"


def _generate_session_id(event_type: str, user_id: str | None) -> str:
    base = f"{event_type}-{user_id or 'system'}-{int(time.time())}"
    return f"sess-{uuid.uuid5(uuid.NAMESPACE_DNS, base).hex[:12]}"


def route_event(event: dict[str, Any]) -> dict[str, Any]:
    """
    Point d'entrée principal de l'orchestrateur.
    Reçoit un événement webhook et le route vers l'agent approprié.

    Structure d'événement attendue :
    {
        "type": "new_user|document_upload|support_message|deal_analysis|weekly_report|profile_update",
        "user_id": "...",          # optionnel selon le type
        "data": {...},             # payload spécifique au type
        "session_id": "...",       # optionnel, généré sinon
        "metadata": {...}          # optionnel
    }

    Returns:
        Réponse standardisée Fundora JSON
    """
    event_type = event.get("type", "")
    user_id = event.get("user_id")
    data = event.get("data", {})
    session_id = event.get("session_id") or _generate_session_id(event_type, user_id)
    metadata = event.get("metadata", {})

    logger.info(f"[Orchestrator] Event: {event_type} | user: {user_id} | session: {session_id}")

    # Audit hook pour traçabilité
    post_tool_use_hook(
        tool_name="orchestrator_route",
        tool_input={"type": event_type, "user_id": user_id},
        tool_result=None,
        agent_name=AGENT_NAME,
        session_id=session_id,
    )

    try:
        if event_type == EventType.NEW_USER:
            return _handle_new_user(user_id, data, session_id)

        elif event_type == EventType.DOCUMENT_UPLOAD:
            return _handle_document_upload(user_id, data, session_id)

        elif event_type == EventType.SUPPORT_MESSAGE:
            return _handle_support_message(user_id, data, session_id)

        elif event_type == EventType.DEAL_ANALYSIS:
            return _handle_deal_analysis(data, session_id)

        elif event_type == EventType.WEEKLY_REPORT:
            return _handle_weekly_report(data, session_id)

        elif event_type == EventType.PROFILE_UPDATE:
            return _handle_profile_update(user_id, data, session_id)

        else:
            return {
                "agent": AGENT_NAME,
                "status": "error",
                "data": {"event_type": event_type},
                "tokens_used": 0,
                "duration_ms": 0,
                "error": f"Type d'événement inconnu: {event_type}",
            }

    except Exception as e:
        logger.exception(f"Erreur orchestrateur pour {event_type}: {e}")
        return {
            "agent": AGENT_NAME,
            "status": "error",
            "data": {"event_type": event_type, "session_id": session_id},
            "tokens_used": 0,
            "duration_ms": 0,
            "error": str(e),
        }


def _handle_new_user(
    user_id: str | None,
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Pipeline complet nouveau user : qualification → KYC.
    data: {profil: {...}, documents: [...], email: str, prenom: str}
    """
    if not user_id:
        return _error(session_id, "user_id requis pour new_user")

    profil = data.get("profil", {})
    documents = data.get("documents", [])

    results = {}
    total_tokens = 0

    # Étape 1 : Qualification du profil
    qual_result = run_qualification(user_id, profil, session_id=f"{session_id}-qual")
    results["qualification"] = qual_result
    total_tokens += qual_result.get("tokens_used", 0)

    # Étape 2 : KYC (si qualification réussie)
    if qual_result.get("status") == "success":
        kyc_result = run_kyc(user_id, documents, profil, session_id=f"{session_id}-kyc")
        results["kyc"] = kyc_result
        total_tokens += kyc_result.get("tokens_used", 0)

    return {
        "agent": AGENT_NAME,
        "status": "success",
        "data": {
            "pipeline": "new_user",
            "user_id": user_id,
            "session_id": session_id,
            "etapes": results,
        },
        "tokens_used": total_tokens,
        "duration_ms": sum(
            r.get("duration_ms", 0) for r in results.values()
        ),
        "error": None,
    }


def _handle_document_upload(
    user_id: str | None,
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Traitement upload document KYC.
    data: {documents: [...], profil: {...}}
    """
    if not user_id:
        return _error(session_id, "user_id requis pour document_upload")

    documents = data.get("documents", [])
    profil = data.get("profil", {})

    result = run_kyc(user_id, documents, profil, session_id=session_id)

    return {
        "agent": AGENT_NAME,
        "status": result.get("status", "error"),
        "data": {
            "pipeline": "document_upload",
            "user_id": user_id,
            "session_id": session_id,
            "kyc": result.get("data", {}),
        },
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": result.get("duration_ms", 0),
        "error": result.get("error"),
    }


def _handle_support_message(
    user_id: str | None,
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Traitement message support chatbot.
    data: {message: str, session_id: str (optionnel)}
    """
    if not user_id:
        return _error(session_id, "user_id requis pour support_message")

    message = data.get("message", "")
    chat_session_id = data.get("session_id", session_id)

    if not message:
        return _error(session_id, "message requis")

    result = run_chatbot(user_id, message, chat_session_id)

    return {
        "agent": AGENT_NAME,
        "status": result.get("status", "error"),
        "data": {
            "pipeline": "support_message",
            "user_id": user_id,
            "chatbot": result.get("data", {}),
        },
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": result.get("duration_ms", 0),
        "error": result.get("error"),
    }


def _handle_deal_analysis(
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Analyse d'opportunités deal sourcing.
    data: {opportunites: [...]}
    """
    opportunites = data.get("opportunites", [])

    if not opportunites:
        return _error(session_id, "opportunites requis pour deal_analysis")

    result = run_deal_sourcing(opportunites, session_id=session_id)

    return {
        "agent": AGENT_NAME,
        "status": result.get("status", "error"),
        "data": {
            "pipeline": "deal_analysis",
            "deal_sourcing": result.get("data", {}),
        },
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": result.get("duration_ms", 0),
        "error": result.get("error"),
    }


def _handle_weekly_report(
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Génération rapport hebdomadaire.
    data: {destinataires: [...], periode: str (optionnel)}
    """
    destinataires = data.get("destinataires", ["equipe@fundora.fr"])
    periode = data.get("periode")

    result = run_reporting(destinataires, session_id=session_id, periode=periode)

    return {
        "agent": AGENT_NAME,
        "status": result.get("status", "error"),
        "data": {
            "pipeline": "weekly_report",
            "reporting": result.get("data", {}),
        },
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": result.get("duration_ms", 0),
        "error": result.get("error"),
    }


def _handle_profile_update(
    user_id: str | None,
    data: dict,
    session_id: str,
) -> dict[str, Any]:
    """
    Mise à jour profil → re-qualification.
    data: {profil: {...}}
    """
    if not user_id:
        return _error(session_id, "user_id requis pour profile_update")

    profil = data.get("profil", {})
    result = run_qualification(user_id, profil, session_id=session_id)

    return {
        "agent": AGENT_NAME,
        "status": result.get("status", "error"),
        "data": {
            "pipeline": "profile_update",
            "user_id": user_id,
            "qualification": result.get("data", {}),
        },
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": result.get("duration_ms", 0),
        "error": result.get("error"),
    }


def _error(session_id: str, message: str) -> dict[str, Any]:
    return {
        "agent": AGENT_NAME,
        "status": "error",
        "data": {"session_id": session_id},
        "tokens_used": 0,
        "duration_ms": 0,
        "error": message,
    }
