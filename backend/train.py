"""Build a chronological benchmark from trusted, complete local Git repositories."""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path

from .analyzer import Git, history, inspect

FEATURE_SCHEMA = "python-maintenance-v1"
COLUMNS = ["loc", "bytes", "complexity", "functions", "classes", "imports", "duplication",
           "commits", "added", "deleted", "churn", "contributors", "bugfixes"]
LEVELS = ["Low", "Medium", "High", "Critical"]


def snapshots(path, days, stride, max_snapshots):
    git = Git(path, seconds=900)
    tip_history = git.run("log", "--first-parent", "--reverse", "--format=%H %cI", "HEAD")
    commits = [(sha, datetime.fromisoformat(date)) for sha, date in
               (line.split() for line in tip_history.decode().splitlines())]
    if git.run("rev-parse", "--is-shallow-repository").strip() == b"true":
        raise ValueError(f"{path} must have complete Git history.")
    if any(first[1] > second[1] for first, second in zip(commits, commits[1:])):
        raise ValueError(f"{path} has non-monotonic first-parent commit dates.")
    eligible = [index for index, (_, date) in enumerate(commits)
                if date + timedelta(days=days) <= commits[-1][1]]
    rows = []
    for index in eligible[::stride][-max_snapshots:]:
        sha, date = commits[index]
        label_end = date + timedelta(days=days)
        end = index
        while end + 1 < len(commits) and commits[end + 1][1] <= label_end:
            end += 1
        git = Git(path, seconds=180)
        result = inspect(git, sha)
        paths = {item["path"].encode() for item in result["files"]}
        future = history(git, commits[end][0], paths, limit=end-index)[0] if end > index else {}
        for file in result["files"]:
            changes = future.get(file["path"].encode(), {})
            if changes.get("added") is None and changes:
                continue
            bugfixes = changes.get("bugfixes", 0)
            churn = changes.get("added", 0) + changes.get("deleted", 0)
            label = 3 if bugfixes >= 3 or churn >= 400 else 2 if bugfixes >= 1 or churn >= 120 else 1 if churn >= 25 else 0
            rows.append(dict(repository=str(path), snapshot=sha, date=date.isoformat(),
                             label_end=label_end.isoformat(), label=label,
                             features=[file["metrics"][key] for key in COLUMNS]))
    return rows


def benchmark(rows):
    dates = sorted({datetime.fromisoformat(row["date"]) for row in rows})
    def counts(subset):
        return {level: sum(row["label"] == index for row in subset) for index, level in enumerate(LEVELS)}
    report = dict(feature_schema=FEATURE_SCHEMA, features=COLUMNS, dataset_size=len(rows), classes=counts(rows))
    if len(dates) < 2:
        return dict(report, status="insufficient data", reason="Need snapshots at multiple dates.")
    cutoff = dates[int(len(dates) * .75)]
    early = [row for row in rows if datetime.fromisoformat(row["label_end"]) < cutoff]
    late = [row for row in rows if datetime.fromisoformat(row["date"]) >= cutoff]
    holdout = None
    for repo in sorted({row["repository"] for row in late}):
        candidate = [row for row in early if row["repository"] != repo]
        test_candidate = [row for row in late if row["repository"] == repo]
        if min(counts(candidate).values()) >= 5 and min(counts(test_candidate).values()) >= 2:
            early, late, holdout = candidate, test_candidate, repo
            break
    report.update(cutoff=cutoff.isoformat(), held_out_repository=holdout, train_size=len(early),
                  test_size=len(late), train_classes=counts(early), test_classes=counts(late))
    if min(report["train_classes"].values()) < 5 or min(report["test_classes"].values()) < 2:
        return dict(report, status="insufficient data",
                    reason="Need at least five training and two test examples per class after the chronological embargo.")
    try:
        import numpy as np
        from sklearn.impute import SimpleImputer
        from sklearn.preprocessing import StandardScaler
        from sklearn.pipeline import make_pipeline
        from sklearn.linear_model import LogisticRegression
        from sklearn.tree import DecisionTreeClassifier
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import classification_report, confusion_matrix, ndcg_score
        from xgboost import XGBClassifier
    except ImportError as exc:
        return dict(report, status="missing dependency", reason=str(exc))
    models = {
        "Logistic Regression": LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42),
        "Decision Tree": DecisionTreeClassifier(max_depth=7, class_weight="balanced", random_state=42),
        "Random Forest": RandomForestClassifier(n_estimators=180, class_weight="balanced", random_state=42, n_jobs=1),
        "XGBoost": XGBClassifier(n_estimators=150, max_depth=4, random_state=42, n_jobs=1),
    }
    x_train = np.array([row["features"] for row in early], dtype=float)
    x_test = np.array([row["features"] for row in late], dtype=float)
    y_train = [row["label"] for row in early]
    y_test = np.array([row["label"] for row in late])
    groups = {}
    for index, row in enumerate(late):
        groups.setdefault((row["repository"], row["snapshot"]), []).append(index)
    results = {}
    for name, model in models.items():
        pipeline = make_pipeline(SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
                                 StandardScaler(), model)
        pipeline.fit(x_train, y_train)
        predictions = pipeline.predict(x_test)
        ranking = pipeline.predict_proba(x_test) @ np.arange(4)
        ndcg = [ndcg_score([y_test[group]], [ranking[group]], k=10) for group in groups.values()
                if len(group) > 1 and y_test[group].any()]
        metrics = classification_report(y_test, predictions, labels=list(range(4)),
                                        target_names=LEVELS, output_dict=True, zero_division=0)
        results[name] = dict(macro_f1=metrics["macro avg"]["f1-score"],
                             per_class={level: metrics[level] for level in LEVELS},
                             confusion=confusion_matrix(y_test, predictions, labels=list(range(4))).tolist(),
                             mean_snapshot_ndcg_at_10=float(np.mean(ndcg)) if ndcg else None)
    return dict(report, status="benchmark complete", models=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", nargs="*", type=Path)
    parser.add_argument("--window-days", type=int, default=60)
    parser.add_argument("--stride", type=int, default=10)
    parser.add_argument("--max-snapshots", type=int, default=25)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if min(args.window_days, args.stride, args.max_snapshots) < 1:
        parser.error("Window, stride and snapshot limit must be positive.")
    paths = list(dict.fromkeys(path.resolve() for path in args.repositories))
    rows = [row for path in paths for row in snapshots(path, args.window_days, args.stride, args.max_snapshots)]
    report = benchmark(rows)
    report.update(window_days=args.window_days, stride=args.stride, max_snapshots=args.max_snapshots)
    encoded = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()

