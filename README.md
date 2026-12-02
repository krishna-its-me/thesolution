# RefactAI

RefactAI explores technical debt in public GitHub repositories. It ranks Python files using measured code and Git history signals and explains which metrics contributed to each score. Analysis history and business importance ratings are stored locally in SQLite.

## Run locally

Prerequisites are Git, Python 3.11 or later, Node.js 20.19+ or 22.12+, and npm. Internet access is needed to install dependencies and retrieve public GitHub repositories.

In one terminal at the workspace root:

```powershell
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

In another:

```powershell
npm install
npm run dev
```

Open http://localhost:5173. No environment variable or GitHub token is required. Set **REFACTAI_DB** to override the default SQLite path, `data/refactai.sqlite3`.

The app is a single-user local demo. Run one backend worker. Saved analyses and reports are shared by anyone who can access that local backend.

## Demo

Submit a public GitHub repository containing Python files, such as `https://github.com/pallets/itsdangerous`. The page polls the saved run while analysis is running. Review the distribution, select a hotspot or filter Files by High or Critical risk, and open its details to see the measured drivers. Assign business importance and find the file's cell in the matrix. Refresh the selected run or reopen it from History, then download its PDF. For small repositories with no High files, select the highest scoring available hotspot.

## Analysis scope

Git reads a bare, shallow clone of the default branch over HTTPS. Repository code, hooks, and dependencies are never executed. Redirects, Git credential helpers, and non-HTTPS protocols are disabled. The temporary clone is removed after analysis. A run has a 105-second Git processing budget, a monitored 75 MiB on-disk clone budget, a 16 MiB per-command read limit, and concurrent execution is capped at two runs. The source analysis accepts up to 500 regular Python files of at most 256 KiB each. Unsupported files, symlinks, submodules, oversized files, and unreadable encodings have explicit skip reasons.

The Git window contains up to 150 first-parent commits ending at the analyzed SHA. Clone depth includes one additional parent when available. The app compares each commit to its first parent, counts initial file additions, and follows exact paths. Renames count as removal and addition rather than carrying earlier path history over. Merge diffs capture the net changes introduced into the default-branch lineage. Distinct contributing Git author emails count as contributors. Likely bug-fix counts are estimates based on words such as `fix`, `bug`, `regression`, and `hotfix` in commit subjects. Binary Git diffs produce unavailable line counts.

Source lines exclude blank and comment-only lines. Complexity starts at one for the module, adds one for each function, and counts branching constructs such as loops, conditionals, exception handlers, boolean operators, comprehensions, and match cases. Function and class counts include nested definitions. Imports count names in import statements. The duplication signal measures the share of repeated 12-token windows within a file after normalizing identifiers and literals. AST fields are unavailable for Python syntax the runtime cannot parse.

## Heuristic v1

Each available metric contributes its weight multiplied by its value divided by its cap, capped at the full weight. The sum is rescaled by the total available weight and rounded to one decimal. Unavailable inputs do not contribute weight. This produces an index on a 0–100 scale rather than a calibrated probability.

| Factor | Cap | Weight |
|---|---:|---:|
| Cyclomatic complexity | 45 | 27 |
| Source lines | 550 | 14 |
| Repeated token windows (%) | 35 | 12 |
| Imported names | 25 | 7 |
| Commits touching file | 16 | 14 |
| Lines added plus deleted | 900 | 12 |
| Estimated bug-fix commits | 5 | 10 |
| Contributors | 6 | 4 |

Low starts at 0, Medium at 25, High at 50, and Critical at 75. Overall repository debt score is the arithmetic mean of eligible file scores. Business importance is a separate user rating and does not affect the score; the matrix preserves unrated files. The weights are interpretable defaults for the demo.

## Historical model benchmark

```powershell
python -m pip install -r requirements-ml.txt
python -m backend.train C:/repos/project-a C:/repos/project-b --window-days 60 --stride 10 --output benchmark.json
```

Use complete, trusted local Git repositories with increasing first-parent commit dates. The CLI samples tracked Python files from historical snapshots and builds the feature vector from the source and history visible at each SHA. Labels use changes at the same path during the following 60 days by default. Rows with binary outcome diffs are excluded because churn is unavailable. Historical rename continuity is outside this benchmark's scope.

| Future changes in the label window | Label |
|---|---|
| 3+ estimated bug fixes or 400+ changed lines | Critical |
| 1+ estimated bug fix or 120+ changed lines | High |
| 25+ changed lines | Medium |
| Below those thresholds | Low |

The benchmark uses the final quarter of distinct snapshot dates for testing. It excludes training rows whose outcome windows reach the cutoff. It holds out an entire repository when train and test class coverage supports that split. Each model has training-only median imputation, missingness indicators, and scaling. The JSON includes dataset size, class distributions, macro F1, per-class precision and recall, a confusion matrix, and mean NDCG@10 across test snapshots with rankable positive outcomes. The four candidates are Logistic Regression, Decision Tree, Random Forest, and XGBoost.

No representative training corpus is bundled. The benchmark reports insufficient data when coverage is missing. The live dashboard uses **Heuristic v1**. A validated model, SHAP explanations, and calibrated probabilities require training and evaluation on a representative corpus.

## Checks

```powershell
python -m unittest discover -s tests -v
python -m compileall -q backend tests
npm run lint
npm run build
```

The fixture suite checks numeric source and Git metrics and historical target isolation. It exercises the actual HTTP API and SQLite with a controlled local Git repository standing in for the remote clone, including invalid URLs, retrieval failure, an unsupported-only repo, rating persistence, and PDF export.

