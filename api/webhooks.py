"""Endpoints webhook FastAPI — point d'entrée de l'orchestrateur Fundora."""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agents.orchestrator import route_event, EventType

logger = logging.getLogger("fundora.api")

app = FastAPI(
    title="Fundora Agent API",
    description="API webhook pour le système multi-agents Fundora (AMF conforme)",
    version="1.0.0",
)

WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")


# ---------------------------------------------------------------------------
# Modèles Pydantic
# ---------------------------------------------------------------------------


class NewUserPayload(BaseModel):
    user_id: str = Field(..., description="ID unique de l'investisseur")
    profil: dict[str, Any] = Field(default_factory=dict, description="Profil investisseur")
    documents: list[dict[str, Any]] = Field(default_factory=list, description="Documents KYC")
    email: str = Field(default="", description="Email de l'investisseur")
    prenom: str = Field(default="", description="Prénom de l'investisseur")


class SupportMessagePayload(BaseModel):
    user_id: str
    message: str = Field(..., min_length=1, description="Message du support")
    session_id: str | None = Field(None, description="ID de session chatbot (multi-tour)")


class DocumentUploadPayload(BaseModel):
    user_id: str
    documents: list[dict[str, Any]] = Field(..., description="Liste des documents uploadés")
    profil: dict[str, Any] = Field(default_factory=dict)


class DealAnalysisPayload(BaseModel):
    opportunites: list[dict[str, Any]] = Field(..., min_length=1, description="Opportunités PME à analyser")


class WeeklyReportPayload(BaseModel):
    destinataires: list[str] = Field(default_factory=lambda: ["equipe@fundora.fr"])
    periode: str | None = Field(None, description="Format: YYYY-WNN (ex: 2024-W15)")


class ProfileUpdatePayload(BaseModel):
    user_id: str
    profil: dict[str, Any] = Field(..., description="Profil mis à jour")


# ---------------------------------------------------------------------------
# Middleware de logging
# ---------------------------------------------------------------------------


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.time()
    request_id = str(uuid.uuid4())[:8]
    logger.info(f"[{request_id}] {request.method} {request.url.path}")
    response = await call_next(request)
    duration_ms = int((time.time() - start) * 1000)
    logger.info(f"[{request_id}] {response.status_code} — {duration_ms}ms")
    return response


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.get("/health")
async def health_check() -> dict:
    """Vérification de l'état du service."""
    return {
        "status": "ok",
        "service": "fundora-agent-api",
        "version": "1.0.0",
        "environment": os.environ.get("ENVIRONMENT", "development"),
    }


@app.post("/webhook/new-user")
async def webhook_new_user(payload: NewUserPayload) -> JSONResponse:
    """
    Webhook déclenché lors de l'inscription d'un nouvel investisseur.
    Lance : qualification → KYC → notifications email.
    """
    event = {
        "type": EventType.NEW_USER,
        "user_id": payload.user_id,
        "data": {
            "profil": payload.profil,
            "documents": payload.documents,
            "email": payload.email,
            "prenom": payload.prenom,
        },
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


@app.post("/webhook/support")
async def webhook_support(payload: SupportMessagePayload) -> JSONResponse:
    """
    Webhook déclenché par un message entrant sur le support.
    Passe par l'agent chatbot avec session persistante.
    """
    event = {
        "type": EventType.SUPPORT_MESSAGE,
        "user_id": payload.user_id,
        "data": {
            "message": payload.message,
            "session_id": payload.session_id,
        },
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


@app.post("/webhook/document-upload")
async def webhook_document_upload(payload: DocumentUploadPayload) -> JSONResponse:
    """
    Webhook déclenché lors de l'upload d'un document KYC.
    Lance la vérification des documents et mise à jour du statut.
    """
    event = {
        "type": EventType.DOCUMENT_UPLOAD,
        "user_id": payload.user_id,
        "data": {
            "documents": payload.documents,
            "profil": payload.profil,
        },
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


@app.post("/webhook/deal-analysis")
async def webhook_deal_analysis(payload: DealAnalysisPayload) -> JSONResponse:
    """
    Webhook pour déclencher l'analyse multi-agents d'opportunités PME.
    Lance 3 sous-agents en parallèle (screening, financier, conformité).
    """
    event = {
        "type": EventType.DEAL_ANALYSIS,
        "data": {"opportunites": payload.opportunites},
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


@app.post("/webhook/weekly-report")
async def webhook_weekly_report(payload: WeeklyReportPayload) -> JSONResponse:
    """
    Webhook pour déclencher le rapport hebdomadaire (idéalement via cron).
    """
    event = {
        "type": EventType.WEEKLY_REPORT,
        "data": {
            "destinataires": payload.destinataires,
            "periode": payload.periode,
        },
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


@app.post("/webhook/profile-update")
async def webhook_profile_update(payload: ProfileUpdatePayload) -> JSONResponse:
    """
    Webhook déclenché lors de la mise à jour du profil investisseur.
    Re-qualification automatique du profil de risque.
    """
    event = {
        "type": EventType.PROFILE_UPDATE,
        "user_id": payload.user_id,
        "data": {"profil": payload.profil},
    }

    result = route_event(event)
    status_code = 200 if result.get("status") == "success" else 500
    return JSONResponse(content=result, status_code=status_code)


# ---------------------------------------------------------------------------
# Entrée principale
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "api.webhooks:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8000)),
        reload=os.environ.get("ENVIRONMENT", "development") == "development",
        log_level="info",
    )
