"""Outils d'envoi d'emails via Resend pour les agents Fundora."""

from __future__ import annotations

import os
from typing import Any


FUNDORA_FROM = "Fundora <noreply@fundora.fr>"


def _error(msg: str) -> dict[str, Any]:
    return {"success": False, "error": msg, "email_id": None}


def _ok(email_id: str) -> dict[str, Any]:
    return {"success": True, "error": None, "email_id": email_id}


def _send(to: str, subject: str, html: str, text: str = "") -> dict[str, Any]:
    """Envoie un email via Resend ou simule l'envoi en mode mock."""
    api_key = os.environ.get("RESEND_API_KEY", "")
    if not api_key or api_key.startswith("re_mock"):
        # mode mock — log sans envoyer
        print(f"[EMAIL MOCK] To: {to} | Subject: {subject}")
        return _ok("mock-email-id-" + subject[:8].replace(" ", "_").lower())

    try:
        import resend
        resend.api_key = api_key
        response = resend.Emails.send({
            "from": FUNDORA_FROM,
            "to": [to],
            "subject": subject,
            "html": html,
            "text": text or subject,
        })
        return _ok(response.get("id", "unknown"))
    except Exception as e:
        return _error(f"Resend error: {e}")


def send_confirmation_kyc(to_email: str, prenom: str) -> dict[str, Any]:
    """Envoie un email de confirmation de début de KYC."""
    if not to_email or "@" not in to_email:
        return _error("email invalide")

    html = f"""
    <h2>Bonjour {prenom},</h2>
    <p>Votre dossier KYC a bien été initié sur Fundora.</p>
    <p>Nous allons analyser vos documents dans les <strong>24-48 heures</strong> ouvrées.</p>
    <p>En cas de pièce manquante ou expirée, vous recevrez une notification.</p>
    <hr>
    <p style="color:#888; font-size:12px">
      Fundora SAS — Plateforme réglementée AMF<br>
      Pour toute question : support@fundora.fr
    </p>
    """
    return _send(to_email, "Votre dossier KYC Fundora a été reçu", html)


def send_kyc_valide(to_email: str, prenom: str) -> dict[str, Any]:
    """Envoie un email de validation du KYC."""
    if not to_email or "@" not in to_email:
        return _error("email invalide")

    html = f"""
    <h2>Félicitations {prenom} ! ✅</h2>
    <p>Votre vérification KYC a été <strong>validée</strong>.</p>
    <p>Vous pouvez désormais investir dans toutes les collectes Fundora.</p>
    <p><a href="https://app.fundora.fr/collectes" style="background:#1a56db; color:white; padding:10px 20px; text-decoration:none; border-radius:5px;">
      Découvrir les collectes
    </a></p>
    """
    return _send(to_email, "KYC validé — Bienvenue chez Fundora !", html)


def send_kyc_document_manquant(
    to_email: str, prenom: str, documents_manquants: list[str]
) -> dict[str, Any]:
    """Notifie l'investisseur des documents KYC manquants."""
    if not to_email or "@" not in to_email:
        return _error("email invalide")
    if not documents_manquants:
        return _error("liste de documents manquants vide")

    docs_html = "".join(f"<li>{doc}</li>" for doc in documents_manquants)
    html = f"""
    <h2>Bonjour {prenom},</h2>
    <p>Votre dossier KYC est presque complet. Il manque les documents suivants :</p>
    <ul>{docs_html}</ul>
    <p><a href="https://app.fundora.fr/kyc/upload">Compléter mon dossier →</a></p>
    """
    return _send(to_email, "Action requise — Documents KYC manquants", html)


def send_rapport_equipe(
    to_emails: list[str], sujet: str, html_content: str
) -> dict[str, Any]:
    """Envoie un rapport hebdomadaire à l'équipe Fundora."""
    if not to_emails:
        return _error("liste de destinataires vide")

    results = []
    for email in to_emails:
        r = _send(email, sujet, html_content)
        results.append(r)

    ok_count = sum(1 for r in results if r["success"])
    return {
        "success": ok_count > 0,
        "error": None if ok_count == len(to_emails) else f"{len(to_emails)-ok_count} échec(s)",
        "sent": ok_count,
        "total": len(to_emails),
    }


def send_alerte_escalade(
    to_email: str, sujet: str, message: str
) -> dict[str, Any]:
    """Envoie une alerte d'escalade (réclamation, gros ticket, etc.)."""
    html = f"""
    <h2 style="color:#dc2626">⚠️ Escalade requise</h2>
    <p><strong>Sujet :</strong> {sujet}</p>
    <p>{message}</p>
    <p style="color:#888; font-size:12px">Alerte générée automatiquement par l'assistant Fundora</p>
    """
    return _send(to_email, f"[ESCALADE] {sujet}", html)
