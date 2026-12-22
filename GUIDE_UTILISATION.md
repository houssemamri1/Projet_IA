# Guide d'utilisation complet

Guide pratique, orienté commandes. Pour l'architecture détaillée, voir [DOCUMENTATION.md](DOCUMENTATION.md).

---

## 1. Prérequis

- Windows (PowerShell), Python 3.11+
- [Ollama](https://ollama.com) installé
- Tesseract (fallback OCR) — optionnel si PaddleOCR suffit
- MySQL/MariaDB accessible en lecture — uniquement si tu utilises `db_server.py`

---

## 2. Installation

```powershell
# Se placer dans le dossier du projet
cd C:\chemin\vers\ollama

# Créer et activer l'environnement virtuel
py -m venv .venv

# Installer les dépendances
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Alternative avec `pyproject.toml` (inclut les dépendances de dev comme `pytest`) :

```powershell
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### Configuration

```powershell
Copy-Item .env.example .env
```

Variables principales de `.env` :

| Variable | Rôle | Défaut |
|---|---|---|
| `OLLAMA_HOST` | URL de l'API Ollama | `http://127.0.0.1:11434` |
| `OLLAMA_MODEL` | Modèle de chat/extraction | `qwen2.5:0.5b` |
| `INVOICE_DIR` / `OUTPUT_DIR` / `LOG_DIR` | Dossiers d'entrée/sortie/logs | `factures` / `output` / `logs` |
| `TESSERACT_CMD` | Chemin de l'exécutable Tesseract (Windows) | vide (cherché dans `PATH`) |
| `OCR_ENGINE` | Moteur OCR | `paddleocr` |
| `RAG_INDEX_DIR` | Dossier de l'index FAISS | `output/.rag_index` |
| `RAG_EMBEDDING_MODEL` | Modèle d'embedding pour le RAG | `nomic-embed-text` |
| `RAG_TOP_K` | Nombre de documents retournés par recherche | `5` |
| `DB_HOST`/`DB_PORT`/`DB_DATABASE`/`DB_USERNAME`/`DB_PASSWORD` | Accès MySQL (`db_server.py` uniquement) | — |

### Tesseract (si PaddleOCR échoue)

```powershell
# Dans .env
TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe
```

---

## 3. Démarrer Ollama et installer les modèles

```powershell
ollama serve
```

Dans un autre terminal :

```powershell
ollama pull qwen2.5:0.5b        # modèle d'extraction/chat (pipeline de factures)
ollama pull nomic-embed-text    # modèle d'embedding (RAG uniquement)
```

Vérifier :

```powershell
ollama list
```

---

## 4. Pipeline d'extraction de factures

1. Déposer les PDF dans `factures/`.
2. Lancer le traitement :

```powershell
.venv\Scripts\python.exe main.py
```

3. Résultats : un JSON par facture dans `output/`, logs dans `logs/invoice_automation.log`.

Comportements à connaître :
- une sortie existante n'est **jamais écrasée** ;
- un hash SHA-256 évite de retraiter une facture déjà traitée (`output/.processed.json`) ;
- pour forcer un retraitement, supprimer/archiver le JSON de sortie **et** retirer l'entrée correspondante de `.processed.json`.

### Exemple rapide avec une facture synthétique

```powershell
.venv\Scripts\python.exe examples\generate_sample_invoice.py
Copy-Item examples\facture_fictive.pdf factures\
.venv\Scripts\python.exe main.py
```

---

## 5. Serveurs MCP

### 5.1 Serveur Ollama (`server.py`)

Expose `ask_qwen`, `ollama_health`, `ask_invoices`, `reindex_invoices`.

```powershell
.venv\Scripts\python.exe server.py
```

Aucune sortie n'est normale : `stdout` est réservé au protocole MCP. Arrêter avec `Ctrl+C`.

Configuration cliente VS Code (`.vscode/mcp.json`) :

```json
{
  "servers": {
    "qwen-ollama": {
      "command": "C:/chemin/vers/ollama/.venv/Scripts/python.exe",
      "args": ["C:/chemin/vers/ollama/server.py"]
    }
  }
}
```

### 5.2 Serveur MySQL en lecture seule (`db_server.py`)

Expose `db_health`, `db_query` (SELECT/SHOW/DESCRIBE/EXPLAIN uniquement).

```powershell
.venv\Scripts\python.exe db_server.py
```

Nécessite les variables `DB_HOST`, `DB_PORT`, `DB_DATABASE`, `DB_USERNAME`, `DB_PASSWORD` dans `.env`.

---

## 6. RAG LangChain sur les factures traitées

Permet de poser des questions en langage naturel sur `output/*.json` (FAISS + Ollama).

### Via le serveur MCP

Outils `reindex_invoices()` et `ask_invoices(question)` exposés par `server.py` (section 5.1).

### En ligne de commande, sans client MCP

```powershell
# Indexer les nouvelles factures
.venv\Scripts\python.exe -c "from src.config import Settings; from src.rag import reindex_invoices; print(reindex_invoices(Settings.load()))"

# Poser une question
.venv\Scripts\python.exe -c "from src.config import Settings; from src.rag import ask_invoices; r = ask_invoices('TA QUESTION ICI', Settings.load()); print(r['answer']); print(r['sources'])"
```

Remplace `TA QUESTION ICI` par ta question réelle (sans apostrophe à l'intérieur, pour ne pas casser la commande PowerShell).

### Réinitialiser l'index

```powershell
Remove-Item output\.rag_index -Recurse -Force
```

### Limite connue

Les factures avec beaucoup de groupes de lignes (centaines de groupes) produisent un texte très long par document, ce qui dilue l'embedding et dégrade le retrieval sur ces factures précises. À corriger si besoin en chunkant ou en résumant le contenu avant indexation.

---

## 7. Tests

```powershell
# Tout le projet
.venv\Scripts\python.exe -m pytest

# Un fichier précis
.venv\Scripts\python.exe -m pytest tests/test_rag.py -v
```

---

## 8. Dépannage rapide

| Symptôme | Vérifier |
|---|---|
| `ollama_health` renvoie `ok: false` | `ollama serve` lancé ? `OLLAMA_HOST` correct ? modèle installé (`ollama list`) ? |
| Aucun texte extrait d'un PDF | PDF vide/chiffré ? PaddleOCR fonctionnel ? `TESSERACT_CMD` défini sous Windows ? |
| Facture jamais retraitée | Hash déjà présent dans `.processed.json` ou dans un JSON existant |
| Sortie refusée (`OutputExistsError`) | Un JSON du même nom existe déjà dans `output/` — renommer/archiver avant relance |
| `ask_invoices` retourne une mauvaise source | Vérifier avec `src.rag._search(settings, question, k=5)` ce qui est réellement remonté |
| `db_query` échoue | Vérifier `DB_HOST`/`DB_PORT`/identifiants et que la requête est un simple `SELECT` |
