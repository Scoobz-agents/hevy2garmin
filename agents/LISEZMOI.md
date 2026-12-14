# Synchronisation Hevy ⇄ Garmin — gratuite

Base : [hevy2garmin](https://github.com/drkostas/hevy2garmin) (open source, gratuit) + 2 agents ajoutés.
Tout tourne sur GitHub Actions (gratuit), sans abonnement en plus de Hevy Pro.

- **Lancement manuel** (par défaut) : onglet Actions → *Hevy <-> Garmin agents* → **Run workflow** (aussi depuis l'appli mobile GitHub).
- **Automatique toutes les 30 min** : Settings → Secrets and variables → Actions → onglet *Variables* → *New repository variable* `AUTO_SYNC` = `true`. Mettre `false` (ou supprimer) pour revenir au manuel.

## Ce que fait chaque agent

| Étape | Agent | Effet |
|---|---|---|
| 1 | `agents/garmin_to_hevy.py` | Séance enregistrée sur la montre → créée dans Hevy (exercices, séries, reps, charges) |
| 2 | `hevy2garmin sync` | Séance enregistrée dans Hevy → fusionnée dans l'activité de la montre (noms, séries, reps, charges + cardio) |
| 3 | `agents/progression.py` | Met à jour les charges cibles des routines Hevy (+2,5 kg, ou +2 kg aux haltères, quand le haut de la fourchette est atteint sur toutes les séries) |
| 4 | `hevy2garmin sync-routines` | Routines Hevy → séances d'entraînement sur la montre (renvoyées seulement si elles ont changé) |

Règle anti-doublon : si une séance existe déjà des deux côtés au même moment, rien n'est recréé.
Pendant une séance, enregistrez dans **une seule** appli (la montre ou Hevy) : l'autre est remplie automatiquement ensuite.

## Installation (une fois, ~15 min)

1. **Clé API Hevy** : hevy.com → Settings → Developer → *Generate API Key*.
2. **Forker** https://github.com/drkostas/hevy2garmin sur votre compte GitHub.
3. **Déployer sur Vercel** (gratuit) en suivant le README du projet : Root Directory `web`, base **Neon Postgres** gratuite.
   Dans le tableau de bord : collez la clé Hevy, connectez Garmin (email + mot de passe, code 2FA si demandé).
   ⚠️ Garmin UE : Garmin Connect → Paramètres → Données → activer *Device Upload*.
4. **Ajouter ces fichiers dans le fork** : dossier `agents/`, `.github/workflows/coach.yml`, et appliquer `routine-rep-range.patch`
   (affiche « 6-10 reps » sur chaque étape de la montre).
5. Dans le fork : Settings → Secrets and variables → Actions → nouveau secret `DATABASE_URL` = l'URL de la base Neon
   (Vercel → Storage → Neon → `.env.local`).
6. Onglet **Actions** du fork → *Hevy <-> Garmin agents* → **Run workflow** pour le premier passage.
   Vos routines Push / Pull / Legs apparaissent dans Garmin Connect → Entraînements, puis sur la montre à la prochaine synchro.
   Ne pas activer en plus l'*Auto-sync* du tableau de bord (ce workflow le remplace).

## Réglages (variables d'environnement du workflow)

- `G2H_GRACE_MINUTES` (30) : délai avant de copier une séance montre → Hevy.
- `PROG_INC_KG` (2.5) / `PROG_INC_DUMBBELL_KG` (2) : incréments de progression.
- Délai Hevy → Garmin : réglage *grace period* dans le tableau de bord hevy2garmin (120 min par défaut).

## Limites à connaître

- Pas de temps réel : la montre ne transmet qu'après l'enregistrement de l'activité → synchro sous ~30 min.
- La montre compte les répétitions automatiquement (parfois faux) : corrigez reps/charge sur la montre en fin de série.
- Accès Garmin non officiel (le même que hevy2garmin) : si Garmin change son système, il faudra mettre à jour le fork.
