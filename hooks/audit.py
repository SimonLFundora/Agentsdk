"""Hooks RGPD, traçabilité et cost tracking pour le système d'agents Fundora."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("fundora.audit")

AUDIT_LOG_PATH = Path(os.environ.get("AUDIT_LOG_PATH", "./logs/audit_kyc.log"))
COST_TRACKING_PATH = Path(os.environ.get("COST_TRACKING_PATH", "./logs/cost_tracking.json"))
GLOBAL_AUDIT_PATH = Path("./logs/audit_global.log")

# Patterns de fichiers sensibles
SENSITIVE_PATTERNS = {"kyc", "investisseur", "pii", "document", "cni", "identit"}

# Coûts Anthropic en USD / million tokens (claude-opus-4-7)
PRIX_INPUT_PER_M = 5.00
PRIX_OUTPUT_PER_M = 25.00


def _ensure_log_dirs() -> None:
    for path in [AUDIT_LOG_PATH, COST_TRACKING_PATH, GLOBAL_AUDIT_PATH]:
        path.parent.mkdir(parents=True, exist_ok=True)


def _mask_pii(text: str) -> str:
    """Masque les données PII dans les chaînes loguées."""
    if not text:
        return ""
    return text[:3] + "*" * max(0, len(text) - 3)


def _is_sensitive_file(filepath: str) -> bool:
    """Détecte si un chemin de fichier contient des données sensibles."""
    lower = filepath.lower()
    return any(pattern in lower for pattern in SENSITIVE_PATTERNS)


def _append_log(path: Path, entry: dict) -> None:
    """Ajoute une entrée JSON à un fichier de log en mode append-safe."""
    _ensure_log_dirs()
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        logger.error(f"Impossible d'écrire dans {path}: {e}")


# ---------------------------------------------------------------------------
# Hook principal : PostToolUse
# ---------------------------------------------------------------------------


def post_tool_use_hook(
    tool_name: str,
    tool_input: dict[str, Any],
    tool_result: Any,
    agent_name: str,
    session_id: str | None = None,
) -> None:
    """
    Hook déclenché après chaque appel d'outil.
    Logge dans audit_global.log.
    Détecte les accès non planifiés à des fichiers sensibles.
    """
    timestamp = datetime.now(timezone.utc).isoformat()

    entry = {
        "timestamp": timestamp,
        "agent": agent_name,
        "tool": tool_name,
        "session_id": session_id,
    }

    # Masquer les données sensibles dans l'input loggué
    safe_input: dict = {}
    for k, v in (tool_input or {}).items():
        if k in {"user_id", "email", "nom", "prenom", "adresse"}:
            safe_input[k] = _mask_pii(str(v))
        elif k == "montant" and isinstance(v, (int, float)) and v > 10_000:
            safe_input[k] = "****"
        else:
            safe_input[k] = v
    entry["input_safe"] = safe_input

    # Détection accès fichiers sensibles hors workflow planifié
    if tool_name in ("Read", "Write", "Edit"):
        filepath = tool_input.get("file_path", tool_input.get("path", ""))
        if filepath and _is_sensitive_file(str(filepath)):
            entry["alerte_sensible"] = True
            _alerte_acces_sensible(agent_name, tool_name, str(filepath), timestamp)

    _append_log(GLOBAL_AUDIT_PATH, entry)


def log_kyc_access(
    user_id: str,
    action: str,
    agent_name: str,
) -> None:
    """Log explicite d'un accès KYC — toujours avec user_id hashé."""
    user_hash = hashlib.sha256(user_id.encode()).hexdigest()[:16]
    entry = {
        "event": "kyc_access",
        "user_hash": user_hash,
        "action": action,
        "agent": agent_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _append_log(AUDIT_LOG_PATH, entry)
    logger.info(f"KYC access logged: {action} by {agent_name} (hash={user_hash})")


def _alerte_acces_sensible(
    agent: str,
    tool: str,
    filepath: str,
    timestamp: str,
) -> None:
    """Envoie une alerte Slack si un fichier sensible est accédé."""
    slack_url = os.environ.get("SLACK_WEBHOOK_URL", "")

    message = (
        f"⚠️ *Alerte RGPD Fundora*\n"
        f"Agent `{agent}` a accédé à un fichier sensible\n"
        f"Outil: `{tool}` | Fichier: `{filepath}`\n"
        f"Timestamp: {timestamp}"
    )

    if slack_url and not slack_url.startswith("https://hooks.slack.com/services/mock"):
        try:
            import httpx
            httpx.post(slack_url, json={"text": message}, timeout=5)
        except Exception as e:
            logger.error(f"Slack alert failed: {e}")
    else:
        logger.warning(f"ALERTE RGPD (mock): {message}")


# ---------------------------------------------------------------------------
# Cost tracking
# ---------------------------------------------------------------------------


def log_session_cost(
    agent_name: str,
    session_id: str,
    input_tokens: int,
    output_tokens: int,
    duration_ms: int,
    model: str = "claude-opus-4-7",
) -> dict[str, Any]:
    """Calcule et enregistre le coût d'une session agent."""
    cout_input = (input_tokens / 1_000_000) * PRIX_INPUT_PER_M
    cout_output = (output_tokens / 1_000_000) * PRIX_OUTPUT_PER_M
    cout_total = round(cout_input + cout_output, 6)

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent_name,
        "session_id": session_id,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cout_usd": cout_total,
        "duration_ms": duration_ms,
    }

    # Charger et mettre à jour le fichier de cost tracking
    _ensure_log_dirs()
    tracking: dict = {"total_usd": 0.0, "sessions": []}
    if COST_TRACKING_PATH.exists():
        try:
            with open(COST_TRACKING_PATH, "r") as f:
                tracking = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    tracking["sessions"].append(entry)
    tracking["total_usd"] = round(
        tracking.get("total_usd", 0) + cout_total, 6
    )
    tracking["last_updated"] = datetime.now(timezone.utc).isoformat()

    try:
        with open(COST_TRACKING_PATH, "w") as f:
            json.dump(tracking, f, indent=2, ensure_ascii=False)
    except OSError as e:
        logger.error(f"Cost tracking write error: {e}")

    return entry


# ---------------------------------------------------------------------------
# Context manager pour mesurer la durée d'une session agent
# ---------------------------------------------------------------------------


class AgentSession:
    """Context manager mesurant durée et coût d'un appel agent."""

    def __init__(self, agent_name: str, session_id: str | None = None):
        self.agent_name = agent_name
        self.session_id = session_id or f"sess-{int(time.time())}"
        self._start: float = 0.0

    def __enter__(self) -> "AgentSession":
        self._start = time.monotonic()
        return self

    def __exit__(self, *_) -> None:
        pass

    def duration_ms(self) -> int:
        return int((time.monotonic() - self._start) * 1000)

    def record(self, input_tokens: int, output_tokens: int, model: str = "claude-opus-4-7") -> dict:
        return log_session_cost(
            self.agent_name,
            self.session_id,
            input_tokens,
            output_tokens,
            self.duration_ms(),
            model,
        )
