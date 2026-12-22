# Guide développeur — automatisation locale de factures

> **Audience :** développeurs, mainteneurs, SRE et responsables techniques.  
> **Version du document :** 1.0 — décembre 2026.  
> **Runtime cible :** Python 3.11+.


## 1. Résumé technique

Le dépôt regroupe deux capacités indépendantes :

1. un pipeline CLI d'analyse de factures PDF ;
2. des serveurs MCP locaux pour Ollama et MySQL/MariaDB.

Le pipeline applique une stratégie **règles déterministes d'abord, modèle local en complément**. Il extrait le texte natif du PDF, active l'OCR si nécessaire, analyse la géométrie des tableaux, interroge Ollama pour compléter les données, valide les champs et les calculs, puis écrit un document JSON sans écrasement.

### Flux principal

```text
PDF → extraction native → OCR si nécessaire → faits déterministes
                                                  + parsing tableau
                                                  + extraction Ollama
                                                        ↓
                                                fusion priorisée
                                                        ↓
                                           validation Pydantic
                                                        ↓
                                           contrôles comptables
                                                        ↓
                                      écriture JSON atomique
```

### Invariants

- Les sorties JSON ne sont jamais écrasées.
- Les traitements identiques sont détectés par empreinte SHA-256.
- Les montants utilisés pour les contrôles sont convertis en `Decimal`.
- Le pipeline reste exploitable si Ollama ne renvoie pas une extraction fiable pour certaines pages, à condition que les données déterministes suffisent.
- `stdout` reste réservé au protocole MCP dans `server.py` et `db_server.py`.

---

## 2. Périmètre

### Inclus

- extraction de PDF textuels avec PyMuPDF ;
- OCR PaddleOCR, puis fallback Tesseract ;
- extraction générique de métadonnées de facture ;
- détection des colonnes et lignes de tableaux ;
- interrogation locale d'Ollama avec réponse JSON ;
- normalisation des dates, nombres et chaînes ;
- contrôles HT, TVA, TTC et cohérence des lignes ;
- déduplication par contenu et détection de doublon métier ;
- exposition MCP d'Ollama et de requêtes SQL en lecture seule.

### Hors périmètre

- garantie de vérité comptable sans contrôle humain ;
- classification automatique multi-fournisseurs ;
- traitement de documents manuscrits ;
- API HTTP ou interface utilisateur ;
- écriture ou synchronisation dans un logiciel comptable ;
- parallélisation multi-processus sécurisée.

---

## 3. Structure du dépôt

| Chemin | Responsabilité |
|---|---|
| `main.py` | Point d'entrée CLI et supervision du lot |
| `server.py` | Serveur MCP pour Ollama |
| `db_server.py` | Serveur MCP MySQL en lecture seule |
| `src/config.py` | Chargement et validation minimale de la configuration |
| `src/extractor.py` | Extraction native et géométrie des PDF |
| `src/ocr.py` | OCR PaddleOCR et Tesseract |
| `src/layout.py` | Modèle géométrique : cellules, lignes et pages |
| `src/table_parser.py` | Détection des tableaux, lignes, groupes et totaux |
| `src/invoice_processor.py` | Orchestration du traitement d'une facture |
| `src/ollama_client.py` | Client HTTP de l'API `/api/generate` |
| `src/prompts.py` | Construction des prompts d'extraction |
| `src/ai_assist.py` | Assistance IA ciblée sur les lignes et vérification |
| `src/validator.py` | Modèles Pydantic, normalisation et contrôles |
| `src/file_manager.py` | SHA-256, registre, doublons et écriture atomique |
| `src/rag.py` | RAG LangChain (FAISS + Ollama) sur `output/*.json` |
| `tests/` | Tests unitaires et tests de composants |
| `examples/` | Génération de documents synthétiques |
| `factures/` | PDF entrants par défaut |
| `output/` | JSON sortants et `.processed.json` |
| `logs/` | Journal d'exécution |

---

## 4. Installation

### 4.1 Environnement Python

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Alternative basée uniquement sur la liste de dépendances :

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 4.2 Configuration locale

```powershell
Copy-Item .env.example .env
```

Le fichier `.env` ne doit pas contenir de secrets committés dans le dépôt.

### 4.3 Ollama

```bash
ollama pull qwen2.5:0.5b
ollama serve
```

Le nom du modèle peut être remplacé au moyen de `OLLAMA_MODEL`. Le serveur MCP `server.py` utilise actuellement `qwen3.5:0.8b` comme valeur par défaut lorsqu'aucune variable n'est fournie.

### 4.4 Tesseract

Tesseract est un binaire externe. Sous Windows, renseigner `TESSERACT_CMD` si son exécutable n'est pas dans `PATH` :

```dotenv
TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe
```

Sous Debian/Ubuntu :

```bash
sudo apt install tesseract-ocr tesseract-ocr-fra
```

---

## 5. Configuration

`Settings.load()` charge `.env` puis résout les chemins relatifs depuis la racine du projet.

| Variable | Défaut pipeline | Description |
|---|---:|---|
| `INVOICE_DIR` | `factures` | Dossier d'entrée |
| `OUTPUT_DIR` | `output` | Dossier des résultats |
| `LOG_DIR` | `logs` | Dossier des journaux |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Endpoint Ollama |
| `OLLAMA_MODEL` | `qwen2.5:0.5b` | Modèle du pipeline |
| `OLLAMA_TIMEOUT` | `180` | Timeout HTTP en secondes |
| `OLLAMA_MAX_RETRIES` | `1` | Reprises après le premier essai |
| `TESSERACT_CMD` | vide | Chemin vers Tesseract |
| `OCR_LANGUAGE` | `fra+eng` | Langues OCR |
| `MIN_TEXT_CHARS` | `50` | Seuil minimal avant OCR |
| `MAX_PROMPT_CHARS` | `24000` | Taille maximale d'un prompt |
| `DECIMAL_TOLERANCE` | `0.01` | Tolérance monétaire |
| `OCR_ENGINE` | `paddleocr` | Paramètre chargé mais non utilisé par la sélection actuelle |

Configuration SQL consommée par `db_server.py` :

| Variable | Défaut |
|---|---:|
| `DB_HOST` | `127.0.0.1` |
| `DB_PORT` | `3306` |
| `DB_DATABASE` | vide |
| `DB_USERNAME` | vide |
| `DB_PASSWORD` | vide |

### Contraintes de configuration

- `OLLAMA_MAX_RETRIES >= 0` ;
- `MIN_TEXT_CHARS >= 1` ;
- `MAX_PROMPT_CHARS >= 1000` ;
- les chemins relatifs sont ancrés à la racine du dépôt ;
- un `DECIMAL_TOLERANCE` invalide provoque une erreur lors du traitement.

---

## 6. Architecture du pipeline

### 6.1 Découverte et identité

`main.py` crée les dossiers, configure le logging, vérifie Ollama puis obtient la liste des PDF directs de `INVOICE_DIR`.

`FileManager.pdf_files()` ne réalise pas de parcours récursif. Les entrées sont triées et les extensions PDF sont comparées sans tenir compte de la casse.

Avant toute extraction :

1. le contenu du PDF est haché avec SHA-256 ;
2. le hash est recherché dans `output/.processed.json` ;
3. il est également recherché dans `source.sha256` des JSON existants.

Résultat positif : traitement ignoré avec le statut `skipped`.

### 6.2 Extraction native et OCR

`extractor.py` ouvre chaque page avec PyMuPDF et produit un `ExtractionResult` contenant :

- le texte agrégé ;
- le texte par page ;
- le nombre de pages ;
- la méthode d'extraction ;
- une géométrie de page exploitable par `table_parser.py`.

Si le texte natif contient moins de `MIN_TEXT_CHARS` caractères :

1. PaddleOCR est exécuté ;
2. Tesseract est utilisé si PaddleOCR échoue ;
3. `EmptyDocumentError` est levée si le texte reste insuffisant.

> **Point d'implémentation :** `OCR_ENGINE` est chargé dans `Settings` mais le processeur sélectionne actuellement PaddleOCR puis Tesseract sans utiliser cette valeur.

### 6.3 Extraction déterministe

`extract_generic_facts()` recherche notamment :

- numéro, date, échéance et devise ;
- période de service ;
- fournisseur et client ;
- SIRET, numéro de TVA et code NAF ;
- moyen de paiement ;
- IBAN, BIC et banque ;
- montants et totaux ;
- lignes textuelles simples.

Cette couche combine expressions régulières, heuristiques de blocs et ordre spatial. Toute évolution doit être couverte par des données synthétiques représentatives.

### 6.4 Analyse géométrique

`parse_invoice_layout()` :

1. détecte les synonymes d'en-têtes ;
2. attribue chaque cellule à une colonne selon ses coordonnées ;
3. construit les lignes détaillées ;
4. ferme les groupes à partir des sous-totaux ;
5. détecte les totaux ;
6. tente un rapprochement arithmétique des montants.

Colonnes recherchées :

- référence ;
- désignation ;
- quantité ;
- prix unitaire ;
- taux de TVA ;
- montant HT ;
- montant TTC.

### 6.5 Assistance Ollama

Le processeur interroge systématiquement le modèle sur la première et la dernière page. Une facture d'une seule page ne produit qu'un appel.

L'appel HTTP utilise `POST /api/generate` avec :

- `stream: false` ;
- `format: "json"` ;
- `temperature: 0` ;
- `seed: 7` ;
- `num_ctx: 4096` ;
- `num_predict: 900`.

Les erreurs réseau sont reprises selon `OLLAMA_MAX_RETRIES`. Une réponse JSON invalide n'est pas reprise automatiquement. Une erreur sur une page est journalisée ; les autres pages et les résultats déterministes peuvent encore alimenter la sortie.

### 6.6 Politique de priorité

```text
Champs structurés
    déterministe non vide > modèle

Lignes
    layout > texte déterministe > IA ciblée vérifiée > modèle général vérifié

Totaux
    layout > faits déterministes > calcul depuis les lignes > modèle
```

Les lignes proposées par l'IA sont filtrées par `verify_lines()` : leurs nombres doivent apparaître dans le texte source et respecter les contrôles arithmétiques prévus.

### 6.7 Validation

`validator.py` définit les modèles Pydantic :

- `InvoiceMeta` ;
- `ServicePeriod` ;
- `Supplier` ;
- `Customer` ;
- `Totals` ;
- `Payment` ;
- `InvoiceDocument`.

Normalisations principales :

- dates `YYYY-MM-DD`, `JJ/MM/AAAA`, `JJ-MM-AAAA`, `JJ.MM.AAAA` ;
- montants français `1 234,56` et anglais `1,234.56` ;
- suppression des espaces de l'IBAN et du BIC ;
- remplacement des chaînes vides ou non textuelles par `null` ;
- rejet des dictionnaires, listes et booléens dans les champs scalaires ;
- ignorance des champs supplémentaires fournis par le modèle.

Les champs suivants sont considérés comme obligatoires pour la qualité, mais leur absence produit un avertissement plutôt qu'une exception :

- `invoice.number` ;
- `invoice.date` ;
- `supplier.name`.

### 6.8 Contrôles comptables

`account_controls()` utilise `Decimal` et vérifie :

- `subtotal_ht + vat = total_ttc` ;
- quantité positive ;
- taux de TVA compris entre 0 et 100 % ;
- `quantity × unit_price = amount_ht` ;
- `amount_ht + TVA = amount_ttc` ;
- somme des lignes égale au sous-total global.

Les écarts inférieurs ou égaux à `DECIMAL_TOLERANCE` sont acceptés. Les anomalies sont ajoutées à `quality.warnings` ; elles ne déclenchent pas de correction automatique des valeurs source.

### 6.9 Déduplication métier et écriture

Après validation, le couple normalisé suivant est comparé aux résultats existants :

```text
(invoice.number, supplier.name)
```

Un doublon métier produit un avertissement, mais n'empêche pas l'écriture si le nom du fichier de sortie est libre.

L'écriture utilise un fichier temporaire puis une création atomique du chemin final. Une destination existante provoque `OutputExistsError`. Après succès, le hash est enregistré dans `output/.processed.json`.

---

## 7. Contrat de sortie JSON

```json
{
  "schema_version": 1,
  "source": {},
  "invoice": {},
  "supplier": {},
  "customer": {},
  "lines": [],
  "totals": {},
  "payment": {},
  "quality": {}
}
```

### `source`

| Champ | Type | Description |
|---|---|---|
| `filename` | `string` | Nom du PDF |
| `format` | `string` | Extension, normalement `pdf` |
| `profile` | `string` | Profil utilisé, actuellement `generic` |
| `sha256` | `string` | Identité du contenu |
| `page_count` | `integer` | Nombre de pages |
| `extraction_method` | `string` | `native`, `paddleocr` ou `ocr` |
| `processed_at` | `string` | ISO 8601 UTC |
| `model` | `string` | Modèle configuré |

### Sections structurées

- `invoice` : numéro, dates, devise, période de service, moyen de paiement ;
- `supplier` : identité, coordonnées et identifiants légaux ;
- `customer` : identité, adresse et identifiants client ;
- `totals` : HT, TVA, TTC, acompte et montant dû ;
- `payment` : méthode, IBAN, BIC, banque, mandat.

### `lines[]`

Chaque groupe contient ses métadonnées d'agence, ses montants et une liste `items` :

```json
{
  "description": "Agence",
  "agency_code": "CODE",
  "agency_name": "Agence",
  "contract_date": "2026-01-01",
  "pricing_mode": "Consommation",
  "subtotal_ht": 100.0,
  "amount_ht": 100.0,
  "vat_rate": 20,
  "item_count": 1,
  "items": []
}
```

Chaque item expose : `item_number`, `reference`, `designation`, `quantity`, `unit_price`, `amount_ht`, `vat_rate`, `vat_amount` et `amount_ttc`.

### `quality`

| Champ | Description |
|---|---|
| `extraction_complete` | Numéro de facture présent et aucune alerte |
| `lines_method` | `layout`, `text`, `ai`, `model` ou `none` |
| `line_count` | Nombre de groupes |
| `detail_line_count` | Nombre de lignes détaillées |
| `warnings` | Avertissements dédupliqués |

---

## 8. Contrats de code

### `InvoiceProcessor.process()`

Entrée : un chemin PDF direct ou absolu.  
Sortie : `ProcessingResult` avec `status=processed` ou `status=skipped`.

Exceptions susceptibles de remonter à l'appelant :

- `EmptyDocumentError` ;
- `PdfExtractionError` ;
- `OcrError` ;
- `OllamaClientError` ;
- `OutputExistsError` ;
- `ValueError` pour une tolérance décimale invalide ;
- erreurs inattendues de dépendances ou d'entrée/sortie.

### `OllamaClient`

- `health() -> tuple[bool, str]` : disponibilité de l'hôte et du modèle ;
- `extract_invoice(prompt, system=...) -> dict[str, Any]` : objet JSON racine obligatoire.

### `FileManager`

- `sha256()` : identité binaire ;
- `is_processed()` : recherche registre et sorties ;
- `is_duplicate_invoice()` : détection de clé métier ;
- `write_invoice()` : création non destructive ;
- `mark_processed()` : mise à jour atomique du registre.

---

## 9. Serveur MCP Ollama

`server.py` crée le serveur `qwen-ollama` avec transport stdio.

### Outils

#### `ask_qwen`

Paramètres :

- `prompt: str` obligatoire et non vide ;
- `system: str = ""` ;
- `temperature: float = 0.2`, comprise entre 0 et 2.

Retour : contenu textuel du message Ollama.

#### `ollama_health`

Retourne l'hôte, le modèle, la disponibilité du service, la présence du modèle et la liste des modèles installés.

### Variables

- `OLLAMA_HOST`, défaut `http://127.0.0.1:11434` ;
- `OLLAMA_MODEL`, défaut `qwen3.5:0.8b`.

### Exécution

```powershell
.venv\Scripts\python.exe server.py
```

Aucun `print()` ne doit être ajouté sur le chemin de démarrage : `stdout` transporte les messages MCP.

---

## 10. Serveur MCP MySQL

`db_server.py` crée le serveur `mysql-readonly`.

### Outils

#### `db_health`

Ouvre une connexion et exécute `SELECT VERSION()`.

#### `db_query`

Exécute une requête paramétrée en lecture seule.

Règles :

- une seule instruction autorisée ;
- préfixe autorisé : `SELECT`, `SHOW`, `DESCRIBE`, `DESC`, `EXPLAIN` ;
- mots d'écriture, DDL, verrouillage et chargement de fichiers interdits ;
- `max_rows` compris entre 1 et 500 ;
- transaction annulée après lecture ;
- paramètres transmis séparément à PyMySQL.

### Exécution

```powershell
.venv\Scripts\python.exe db_server.py
```

Cette protection applicative doit être complétée par un utilisateur MySQL dont les privilèges sont réellement limités en lecture seule.

---

## 11. Exécution et observabilité

### Traitement d'un lot

```powershell
.venv\Scripts\python.exe main.py
```

Sortie console attendue :

```text
OK       facture.pdf -> output/facture.json
SKIPPED  copie.pdf: already processed (content hash)
ERROR    invalide.pdf: see logs/invoice_automation.log
Summary: processed=1 skipped=1 failed=1
```

### Codes de sortie

| Code | Signification |
|---:|---|
| `0` | Traitement terminé sans échec |
| `1` | Au moins un PDF a échoué |
| `2` | Ollama ou le modèle requis est indisponible avant le lot |

### Logs

Le logger écrit :

- dans `logs/invoice_automation.log` ;
- sur `stderr`.

Format :

```text
date | niveau | module | message
```

Les erreurs inattendues sont journalisées avec leur trace avant l'affichage d'un message synthétique dans le terminal.

---

## 12. Tests

### Exécution

```powershell
.venv\Scripts\python.exe -m pytest
```

`pyproject.toml` configure `tests/` comme répertoire de découverte et active le mode silencieux `-q`.

### Couverture fonctionnelle existante

| Fichier | Domaine |
|---|---|
| `test_extraction.py` | Extraction PDF et absence de texte |
| `test_validation.py` | Normalisation et contrôles comptables |
| `test_table_parser.py` | Tableaux, groupes, TVA et lignes inline |
| `test_ollama.py` | Client Ollama et réponses JSON |
| `test_file_manager.py` | Hachage, doublons et écriture |
| `test_db_server.py` | Requêtes SQL en lecture seule |
| `test_server.py` | Outils MCP Ollama |

### Règles de test pour une évolution

Toute modification d'extraction ou de validation doit ajouter au minimum :

- un cas nominal ;
- un cas incomplet ou `null` ;
- un cas numériquement incohérent ;
- un cas vérifiant qu'aucune valeur n'est inventée ;
- si applicable, un test de régression sur une facture synthétique multi-page.

Ne jamais ajouter une vraie facture client dans les fixtures de test.

---

## 13. Guide de contribution

### Convention de développement

- Ajouter la logique métier dans `src/`, pas dans `main.py`.
- Préserver l'indépendance des dépendances externes derrière leurs modules clients.
- Utiliser `Decimal` pour les comparaisons monétaires.
- Ne pas convertir les montants trop tôt en `float` dans les nouvelles validations.
- Ne pas écraser les sorties existantes.
- Conserver `stdout` libre dans les serveurs MCP.
- Consigner les erreurs attendues avec contexte ; éviter les données sensibles dans les messages.
- Ajouter ou mettre à jour les tests sous `tests/` pour tout changement de comportement.

### Validation locale avant merge

```powershell
.venv\Scripts\python.exe -m pytest
```

Un test d'intégration contrôlé peut ensuite être exécuté avec un PDF synthétique :

```powershell
.venv\Scripts\python.exe main.py
```

Critères de revue :

- la valeur déterministe reste prioritaire ;
- aucune hallucination du modèle n'entre dans le JSON ;
- les `warnings` restent explicites ;
- les dates et nombres sont normalisés ;
- aucun fichier de sortie précédent n'est modifié ;
- le registre `.processed.json` reste cohérent ;
- les secrets ne sont ni loggés ni committés.

---

## 14. Sécurité et confidentialité

Le pipeline manipule des données potentiellement sensibles :

- SIRET et TVA ;
- adresses, téléphones et courriels ;
- IBAN, BIC et mandats ;
- montants et contrats.

Mesures obligatoires :

- ne pas committer `.env`, PDF réels ou JSON clients ;
- limiter les privilèges du compte MySQL à la lecture ;
- restreindre l'accès aux dossiers `factures/`, `output/` et `logs/` ;
- ne pas transmettre les prompts à un endpoint non approuvé ;
- masquer les données sensibles dans les tickets, logs partagés et fixtures ;
- conserver les dépendances et l'environnement Python à jour après qualification.

Ollama est local par défaut, mais un `OLLAMA_HOST` distant déplace le texte de facture vers ce service. Cette configuration doit être validée conformément aux règles de confidentialité applicables.

---

## 15. Limitations connues

### OCR

- sensibilité au bruit, à l'inclinaison et à la faible résolution ;
- difficultés sur les colonnes très rapprochées ou fusionnées ;
- absence de stratégie dédiée aux documents manuscrits.

### Extraction métier

- règles principalement orientées français ;
- support anglais partiel ;
- sensibilité à l'ordre des blocs produit par le PDF ;
- tableaux multipages ou structures atypiques à qualifier spécifiquement.

### Modèle local

- le mode JSON garantit la forme demandée, pas l'exactitude ;
- les petits modèles peuvent échouer sur les longues listes ;
- les champs absents doivent rester `null`, mais la vérification humaine demeure nécessaire.

### Concurrence

Le traitement CLI est séquentiel. Le registre et le nom de sortie ne sont pas conçus pour plusieurs processus concurrents.

---

## 16. Dette technique suivie

1. `OCR_ENGINE` est exposé mais ignoré par `InvoiceProcessor`.
2. Le pipeline et `server.py` ont des modèles Ollama par défaut différents.
3. `requirements.txt` et `pyproject.toml` ne contraignent pas identiquement PaddlePaddle.
4. Le registre `.processed.json` n'est pas protégé contre plusieurs écrivains simultanés.
5. La déduplication métier ne bloque pas l'écriture d'un nouveau fichier.
6. Le schéma JSON n'est pas encore publié sous forme de JSON Schema versionné.
7. `validator.py` ne modélise pas les lignes : elles sont normalisées séparément dans le pipeline.

### Priorités recommandées

**P0 — fiabilité :** aligner les dépendances, choisir effectivement `OCR_ENGINE`, définir une politique explicite pour les erreurs de modèle.

**P1 — contrat :** publier un JSON Schema, rendre les champs obligatoires configurables, distinguer erreur bloquante et avertissement qualité.

**P2 — exploitation :** verrouiller le registre, ajouter des métriques et structurer les logs.

---

## 17. Dépannage

### Modèle non installé

```bash
ollama pull <modele>
```

Vérifier ensuite `ollama list` et la valeur de `OLLAMA_MODEL`.

### Ollama indisponible

- vérifier `OLLAMA_HOST` ;
- démarrer l'application ou `ollama serve` ;
- tester `GET /api/tags` sur l'hôte configuré.

### Aucun texte exploitable

- vérifier que le PDF n'est pas vide ou chiffré ;
- vérifier PaddleOCR et son environnement ;
- installer les langues Tesseract ;
- définir `TESSERACT_CMD` sous Windows ;
- inspecter les coordonnées et le rendu OCR avant de modifier le seuil global.

### Lignes absentes

Inspecter `quality.lines_method` :

- `none` : aucune source n'a produit une ligne fiable ;
- `model` ou `ai` : les règles ont échoué et la sortie dépend davantage du modèle ;
- `layout` ou `text` : vérifier les en-têtes, sous-totaux et cellules détectés.

### Facture déjà traitée

Le hash existe dans `.processed.json` ou dans un JSON de sortie. Pour un retraitement volontaire, archiver le résultat existant puis retirer intentionnellement les deux références après validation.

### Sortie existante

Le programme refuse de l'écraser. Renommer ou archiver l'ancienne sortie avant relance.

---

## 18. Références rapides

- Entrée CLI : `main.py`
- Orchestration : `src/invoice_processor.py`
- Configuration : `src/config.py`
- Extraction : `src/extractor.py`
- OCR : `src/ocr.py`
- Tableaux : `src/table_parser.py`
- Validation : `src/validator.py`
- Fichiers : `src/file_manager.py`
- Ollama : `src/ollama_client.py`
- RAG : `src/rag.py`
- MCP Ollama : `server.py`
- MCP MySQL : `db_server.py`
- Tests : `tests/`
