# Automatisation locale d'analyse de factures PDF

> La documentation technique complète, incluant l'architecture, le flux de données, les modules, le schéma JSON, la configuration et le dépannage, est disponible dans [DOCUMENTATION.md](DOCUMENTATION.md).

Pipeline Python 3.11+ local : extraction PyMuPDF, OCR Tesseract, JSON avec Ollama/Qwen, validation Pydantic et contr?les `Decimal`.

## Architecture

- `src/config.py` : configuration centralis?e.
- `src/extractor.py` : texte natif multipage.
- `src/ocr.py` : OCR des PDF scann?s.
- `src/ollama_client.py` : API `/api/generate`, JSON contraint, retries et sant?.
- `src/prompts.py` : prompt d?extraction.
- `src/validator.py` : Pydantic, normalisation et contr?les comptables.
- `src/invoice_processor.py` : orchestration.
- `src/file_manager.py` : SHA-256, doublons et sorties atomiques sans ?crasement.
- `main.py` : scan automatique et r?sum?.
- `examples/` : facture fictive et r?sultat attendu.
- `server.py` : serveur MCP historique s?par?.

Le mod?le est interchangeable via `OLLAMA_MODEL` et vaut `qwen2.5:0.5b` par d?faut.

## Pr?requis et installation

Pr?requis : Python 3.11+, Ollama d?marr?, mod?le t?l?charg? avec `ollama pull qwen2.5:0.5b`, Tesseract pour les scans.

Windows :

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Linux/macOS :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Sous Debian/Ubuntu, installer `tesseract-ocr tesseract-ocr-fra`. Sous Windows, ajouter Tesseract ? `PATH` ou d?finir `TESSERACT_CMD` dans `.env`.

## Ex?cution

D?poser les PDF dans `factures/`, d?marrer Ollama et lancer `python main.py` dans l?environnement virtuel. Les JSON vont dans `output/` et les journaux dans `logs/`. Les sorties existantes ne sont pas ?cras?es et un hash SHA-256 ?vite le retraitement.

## Exemple et tests

G?n?rer l?exemple avec `python examples/generate_sample_invoice.py`, puis copier `examples/facture_fictive.pdf` dans `factures/`. Le fichier `examples/resultat_attendu.json` montre la structure m?tier.

Ex?cuter les tests avec `python -m pytest`. Ils couvrent extraction, PDF vide/scann?, Ollama, JSON invalide, Pydantic, calculs, doublons et g?n?ration JSON.

## Contr?les

Les dates sont normalis?es en `YYYY-MM-DD`, les absences en `null`, et les montants restent des `Decimal` durant les calculs. Les contr?les v?rifient $TotalHT + TVA = TotalTTC$, $Quantit? \times PrixUnitaireHT = TotalLigneHT$, les taux de TVA, les totaux et les champs obligatoires. Aucune valeur extraite n?est corrig?e automatiquement.

## Limites

Qwen 2.5 0.5B est l?ger mais moins fiable sur les tableaux complexes et l?OCR bruit?. Le mode JSON garantit la syntaxe, pas l?exactitude. V?rifier `warnings`, `missing_fields` et `uncertain_fields`; un mod?le plus grand peut ?tre choisi sans modifier le code m?tier.

## Serveur MCP historique

Les notes historiques ci-dessous concernent uniquement `server.py`, conserv? s?par?ment du pipeline. Il r?serve `stdout` au protocole stdio.

# Qwen Ollama MCP

Serveur MCP Python local utilisant Ollama et `qwen3.5:0.8b`.

## Fonctionnalités

- `ask_qwen` : envoie une question au modèle local.
- `ollama_health` : vérifie l’API Ollama et la présence du modèle.
- Transport `stdio`, adapté à VS Code et aux autres clients MCP locaux.

## Prérequis

- Windows avec Python 3.11+
- Ollama installé
- Modèle installé : `ollama run qwen3.5:0.8b`

Le stockage des modèles de cet ordinateur est configuré sur `V:\ollama-models` avec la variable utilisateur `OLLAMA_MODELS`.

## Installation

Dans le dossier du projet :

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## Démarrage d’Ollama

L’application Ollama doit tourner en arrière-plan. Si nécessaire :

```powershell
& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve
```

Garde ce terminal ouvert pendant l’utilisation du serveur MCP.

## Exécution du serveur

```powershell
.venv\Scripts\python.exe server.py
```

Le serveur attend ensuite un client MCP sur `stdio`. L’absence de sortie est normale : `stdout` est réservé au protocole MCP.

## Utilisation dans VS Code

Le fichier `.vscode/mcp.json` configure le serveur `qwen-ollama`. Ouvre la vue MCP de VS Code, démarre ce serveur, puis sélectionne l’outil `ask_qwen` dans un agent compatible.

Variables disponibles dans `.vscode/mcp.json` :

- `OLLAMA_HOST` : API locale, par défaut `http://127.0.0.1:11434`
- `OLLAMA_MODEL` : modèle, par défaut `qwen3.5:0.8b`
- `OLLAMA_MODELS` : dossier des modèles, actuellement `V:\ollama-models`

## Tests

```powershell
.venv\Scripts\python.exe -m pytest
```

## Débogage

1. Vérifie le modèle : `ollama list`.
2. Vérifie l’API : `ollama_health` via le client MCP.
3. Si Ollama est arrêté, relance l’application ou `ollama serve`.
4. Ne place pas de `print()` dans le chemin de démarrage du serveur, car cela peut corrompre le transport `stdio`.

Le protocole MCP et le modèle sont indépendants : MCP expose les outils et Qwen produit uniquement les réponses appelées par le serveur.
