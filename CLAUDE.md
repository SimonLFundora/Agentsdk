# CLAUDE.md — Fundora Agent System

## Contexte Fundora

Fundora est une fintech française fondée en 2025 qui démocratise le private equity.
Les particuliers peuvent investir dans des fonds top quartile dès 100€ via un **SPV** (Special Purpose Vehicle) indépendant.
Chaque collecte est une levée de fonds encadrée par l'**AMF** (Autorité des Marchés Financiers).

### Vocabulaire métier
- **Collecte** : opération de levée de fonds pour un fonds PE ciblé
- **SPV** : entité juridique créée pour chaque collecte, portant l'investissement
- **KYC** : Know Your Customer — vérification réglementaire obligatoire avant investissement
- **Ticket** : montant investi par un particulier dans une collecte
- **TRI** : Taux de Rendement Interne — métrique de performance des fonds PE

---

## Règles Absolues (RGPD & Sécurité)

1. **NE JAMAIS** logger de données KYC en clair (nom, prénom, adresse, CNI, numéro fiscal)
2. **NE JAMAIS** écrire de données PII dans des fichiers non-chiffrés
3. **TOUJOURS** chiffrer les identifiants personnels avant stockage en log
4. **TOUJOURS** masquer les données financières dans les logs (ex: `****` pour IBAN, montants > 10k€)
5. **ALERTER** si un accès à un fichier KYC est détecté hors workflow planifié
6. **EXPIRER** les sessions KYC après 30 minutes d'inactivité
7. **TRACER** chaque accès aux données sensibles dans `audit_kyc.log`
8. Tout document de plus de 3 mois doit déclencher une alerte d'expiration

---

## Stack Technique

```
Python       3.11
Framework    FastAPI 0.110+
LLM SDK      anthropic (official Python SDK)
Base de données  Supabase (PostgreSQL)
Email        Resend
Paiements    Stripe
```

### Conventions de code
- Type hints obligatoires sur toutes les fonctions publiques
- Docstrings courtes (une ligne) sur les classes d'agents
- Gestion d'erreurs via retour JSON structuré, jamais d'exceptions brutes en surface
- Constantes en UPPER_SNAKE_CASE, variables en snake_case
- Les agents retournent TOUJOURS le schéma JSON standardisé (voir bas de fichier)

---

## Schéma Base de Données Supabase (simplifié)

```sql
-- Investisseurs
investisseurs (
  id UUID PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  nom TEXT,
  prenom TEXT,
  statut_kyc TEXT DEFAULT 'pending',  -- pending|en_cours|valide|refuse
  score_profil INTEGER,               -- 0-100
  classification TEXT,                -- CONSERVATEUR|EQUILIBRE|DYNAMIQUE|AGRESSIF
  created_at TIMESTAMPTZ DEFAULT NOW()
)

-- Collectes
collectes (
  id UUID PRIMARY KEY,
  nom TEXT NOT NULL,
  description TEXT,
  objectif_eur NUMERIC,
  montant_collecte_eur NUMERIC DEFAULT 0,
  statut TEXT DEFAULT 'active',       -- active|fermee|annulee
  date_fin TIMESTAMPTZ,
  ticket_minimum_eur NUMERIC DEFAULT 100,
  secteur TEXT,
  niveau_risque TEXT,
  horizon_ans INTEGER,
  created_at TIMESTAMPTZ DEFAULT NOW()
)

-- Transactions
transactions (
  id UUID PRIMARY KEY,
  investisseur_id UUID REFERENCES investisseurs(id),
  collecte_id UUID REFERENCES collectes(id),
  montant_eur NUMERIC NOT NULL,
  statut TEXT DEFAULT 'pending',      -- pending|confirme|annule
  created_at TIMESTAMPTZ DEFAULT NOW()
)

-- Documents KYC
documents_kyc (
  id UUID PRIMARY KEY,
  investisseur_id UUID REFERENCES investisseurs(id),
  type_document TEXT,                 -- cni|passeport|justificatif_domicile|bulletin_salaire
  statut TEXT DEFAULT 'pending',      -- pending|valide|refuse|expire
  date_upload TIMESTAMPTZ DEFAULT NOW(),
  date_expiration TIMESTAMPTZ
)

-- Audit
audit_logs (
  id UUID PRIMARY KEY,
  agent_name TEXT,
  action TEXT,
  resource_id TEXT,
  timestamp TIMESTAMPTZ DEFAULT NOW(),
  tokens_used INTEGER
)
```

---

## Format de Réponse JSON Standardisé

Tous les agents doivent retourner ce schéma :

```json
{
  "agent": "nom_agent",
  "status": "success|error|escalate",
  "data": {},
  "tokens_used": 0,
  "duration_ms": 0,
  "error": null
}
```

- `status: "escalate"` indique qu'une intervention humaine est requise
- `error` est `null` en cas de succès, sinon un message descriptif
- `tokens_used` doit être tracé pour le cost tracking
- `duration_ms` permet de monitorer la latence

---

## Modèle Claude

Utiliser **`claude-opus-4-7`** pour tous les agents en production.
Utiliser **`claude-haiku-4-5`** pour les sous-agents de veille et tâches légères.
Activer `thinking: {"type": "adaptive"}` pour les agents de qualification et KYC.

---

## Variables d'Environnement Requises

```
ANTHROPIC_API_KEY      Clé API Anthropic
SUPABASE_URL           URL du projet Supabase
SUPABASE_KEY           Clé service Supabase (service_role)
RESEND_API_KEY         Clé API Resend pour emails
STRIPE_SECRET_KEY      Clé secrète Stripe
SLACK_WEBHOOK_URL      Webhook Slack pour alertes (optionnel)
ENVIRONMENT            production|staging|development
```
