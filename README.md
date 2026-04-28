# Fundora Agent SDK

Système multi-agents IA pour la plateforme Fundora (private equity, conforme AMF).

## Architecture

```
agents/
  qualification.py   # Score de profil investisseur (0-100), classification AMF
  kyc.py             # Onboarding KYC multi-étapes
  chatbot.py         # Support 24/7 avec sessions multi-tours
  deal_sourcing.py   # Veille PME — 3 sous-agents en parallèle
  reporting.py       # Rapport hebdomadaire KPIs + alertes
  orchestrator.py    # Routeur maître des événements webhook
tools/
  supabase_tools.py  # CRUD Supabase + mock data
  email_tools.py     # Emails Resend + mode mock
  scoring_tools.py   # Calcul score et classification
  kyc_tools.py       # Vérification documents, cohérence, rapport pré-AMF
hooks/
  audit.py           # RGPD : logs hachés, alertes Slack, cost tracking
api/
  webhooks.py        # API FastAPI — 6 endpoints webhook
```

## Installation

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Remplir les variables dans .env
```

## Variables d'environnement

| Variable | Requis | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | Oui | Clé API Anthropic |
| `SUPABASE_URL` | Non | URL Supabase (mock si absent) |
| `SUPABASE_KEY` | Non | Clé Supabase (mock si absent) |
| `RESEND_API_KEY` | Non | Clé Resend email (mock si `re_mock*` ou absent) |
| `SLACK_WEBHOOK_URL` | Non | Webhook Slack pour alertes RGPD |
| `ENVIRONMENT` | Non | `development` (défaut) ou `production` |
| `AUDIT_LOG_PATH` | Non | Chemin log KYC (défaut : `./logs/audit_kyc.log`) |
| `COST_TRACKING_PATH` | Non | Chemin cost tracking (défaut : `./logs/cost_tracking.json`) |

## Lancement de l'API

```bash
# Développement
uvicorn api.webhooks:app --reload --port 8000

# Production
uvicorn api.webhooks:app --host 0.0.0.0 --port 8000 --workers 4
```

## Endpoints

| Méthode | Endpoint | Agent déclenché |
|---|---|---|
| `GET` | `/health` | — |
| `POST` | `/webhook/new-user` | qualification → KYC |
| `POST` | `/webhook/support` | chatbot (session persistante) |
| `POST` | `/webhook/document-upload` | KYC |
| `POST` | `/webhook/deal-analysis` | deal_sourcing (3 sous-agents parallèles) |
| `POST` | `/webhook/weekly-report` | reporting |
| `POST` | `/webhook/profile-update` | qualification |

## Exemples d'utilisation

### Qualifier un investisseur

```python
from agents.qualification import run_qualification

result = run_qualification(
    user_id="usr_123",
    profil={
        "age": 35,
        "revenus_annuels": 75000,
        "patrimoine_financier": 150000,
        "horizon_ans": 7,
        "perte_max_acceptable_pct": 20,
        "experience": "intermediaire",
    },
)
print(result["data"]["classification"])  # "DYNAMIQUE"
print(result["data"]["score"])           # ex: 62
```

### Chatbot support (multi-tour)

```python
from agents.chatbot import run_chatbot

result = run_chatbot(
    user_id="usr_123",
    message="Quelles collectes correspondent à mon profil ?",
    session_id="chat-sess-001",
)
print(result["data"]["reponse"])
```

### Analyse deal sourcing

```python
from agents.deal_sourcing import run_deal_sourcing

result = run_deal_sourcing([
    {
        "nom": "TechPME SAS",
        "secteur": "SaaS B2B",
        "revenus_annuels": 2_000_000,
        "croissance_pct": 35,
        "valorisation": 8_000_000,
    }
])
print(result["data"]["resultats"][0]["synthese"]["recommandation"])
```

### Via webhook (événement orchestrateur)

```python
from agents.orchestrator import route_event

result = route_event({
    "type": "new_user",
    "user_id": "usr_456",
    "data": {
        "profil": {"age": 40, "revenus_annuels": 90000, "horizon_ans": 10, "experience": "experimente"},
        "documents": [{"type": "cni_passeport", "date_upload": "2024-01-15"}],
        "email": "jean@example.com",
        "prenom": "Jean",
    },
})
```

## Format de réponse standardisé

Tous les agents retournent :

```json
{
  "agent": "qualification",
  "status": "success|error|review_required",
  "data": { ... },
  "tokens_used": 1250,
  "duration_ms": 3420,
  "error": null
}
```

## Conformité RGPD

- Les `user_id` sont hashés SHA-256 dans tous les logs
- Les montants > 10 000€ sont masqués dans `audit_global.log`
- Les accès à des fichiers sensibles (kyc, pii, cni…) déclenchent une alerte Slack
- Aucune donnée PII n'est stockée en clair dans les logs

## Tests avec données mock

Sans configuration Supabase/Resend, le système utilise automatiquement des données mock :

```bash
python -c "
from agents.qualification import run_qualification
r = run_qualification('mock_user_1', {
    'age': 30, 'revenus_annuels': 60000, 'patrimoine_financier': 100000,
    'horizon_ans': 8, 'perte_max_acceptable_pct': 25, 'experience': 'intermediaire'
})
print(r['status'], r.get('data', {}).get('classification'))
"
```

## Modèles utilisés

| Agent | Modèle |
|---|---|
| qualification, kyc, chatbot, reporting | `claude-opus-4-7` |
| deal_sourcing (orchestrateur) | `claude-opus-4-7` |
| deal_sourcing (sous-agents screening/financier/conformité) | `claude-haiku-4-5` |
