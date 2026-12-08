"""Train local frustration classifiers and evaluate them on unseen participants."""
import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import LinearSVC
from threadpoolctl import threadpool_limits


def metrics(rows, pred):
    tn, fp, fn, tp = map(int, confusion_matrix(rows.label, pred, labels=[0, 1]).ravel())
    def ratio(a, b):
        return a/b if b else None
    precision, recall = ratio(tp, tp+fp), ratio(tp, tp+fn)
    specificity = ratio(tn, tn+fp)
    both = recall is not None and specificity is not None
    pos_f1 = ratio(2*tp, 2*tp+fp+fn) if tp+fn else None
    neg_f1 = ratio(2*tn, 2*tn+fp+fn) if tn+fp else None
    episodes, hits = set(), set()
    for row, prediction in zip(rows.itertuples(), pred):
        if row.label == 1:
            keys = {(row.source_recording, e) for e in json.loads(row.episode_id)}
            episodes.update(keys)
            if prediction == 1:
                hits.update(keys)
    return {"n":len(rows), "positives":tp+fn, "accuracy":ratio(tp+tn,len(rows)),
            "balanced_accuracy":(recall+specificity)/2 if both else None,
            "precision":precision, "recall":recall, "f1":pos_f1,
            "macro_f1":(pos_f1+neg_f1)/2 if both else None, "specificity":specificity,
            "tn":tn, "fp":fp, "fn":fn, "tp":tp, "eligible_episodes":len(episodes),
            "detected_episodes":len(hits), "episode_recall":ratio(len(hits),len(episodes))}


def fit(args):
    manifest = pd.read_csv(args.manifest)
    steps = manifest.groupby("source_recording").start_sec.diff().dropna()
    if not len(steps) or not np.allclose(steps,args.stride):
        raise ValueError("Stride differs from the full window manifest")
    base = manifest.dropna(subset=["label"]).copy()
    base["label"] = base.label.astype(int)
    if not base.label.isin([0,1]).all() or not base.clip_id.is_unique:
        raise ValueError("Invalid labels or duplicate windows")
    data = base.copy()
    for mode in ("audio","visual"):
        features = pd.read_parquet(args.features/f"{mode}.parquet")
        if set(features.clip_id) != set(base.clip_id):
            raise ValueError(f"{mode} extraction does not cover the same manifest")
        data = data.merge(features, on="clip_id", validate="one_to_one")
    data = data.replace([np.inf,-np.inf], np.nan)
    audio = [c for c in data if c.startswith("a_")]
    visual = [c for c in data if c.startswith("v_")]
    if len(audio) != 88 or len(visual) != 208:
        raise ValueError(f"Unexpected feature counts: audio={len(audio)}, visual={len(visual)}")
    audible = data[audio].notna().any(axis=1)
    visible = data[visual].notna().any(axis=1)
    common = audible & visible
    people = sorted(data.participant_id.unique())
    if len(people) < 2:
        raise ValueError("LOSO needs at least two participants")
    models = {
        "majority": DummyClassifier(strategy="most_frequent"),
        "logistic": make_pipeline(SimpleImputer(strategy="median",keep_empty_features=True), StandardScaler(),
                                  LogisticRegression(C=1, class_weight="balanced",max_iter=2000,random_state=42)),
        "linear_svm": make_pipeline(SimpleImputer(strategy="median",keep_empty_features=True), StandardScaler(),
                                    LinearSVC(C=0.1,dual="auto",class_weight="balanced",max_iter=5000,random_state=42)),
        "random_forest": make_pipeline(SimpleImputer(strategy="median",keep_empty_features=True),
                                       RandomForestClassifier(n_estimators=120,min_samples_leaf=5,
                                                              class_weight="balanced",random_state=42,n_jobs=2)),
    }
    args.out.mkdir(parents=True, exist_ok=False)
    quality = data[["participant_id","label","face_coverage","rms_dbfs","clipped_fraction"]].copy()
    quality = quality.assign(audio=audible, visual=visible, both=common, neither=~(audible|visible))
    quality.groupby(["participant_id","label"]).agg(
        windows=("label","size"),usable_audio=("audio","sum"),usable_visual=("visual","sum"),
        usable_both=("both","sum"),neither=("neither","sum"),mean_face_coverage=("face_coverage","mean"),
        median_rms_dbfs=("rms_dbfs","median"),mean_clipped_fraction=("clipped_fraction","mean")
    ).to_csv(args.out/"quality.csv")
    predictions, scores, skips = [], [], []
    bundles = {}
    for mode, columns, available in (("audio",audio,audible),("visual",visual,visible),
                                     ("audiovisual",audio+visual,common)):
        for name, estimator in models.items():
            folds = []
            for person in people:
                train = available & data.participant_id.ne(person)
                test = available & data.participant_id.eq(person)
                if data.loc[train,"label"].nunique() < 2 or not test.any():
                    skips.append({"modality":mode,"model":name,"person":person,
                                  "reason":"one-class training data or empty test set"})
                    continue
                model = clone(estimator).fit(data.loc[train,columns],data.loc[train,"label"])
                x = data.loc[test,columns]
                part = data.loc[test,["participant_id","source_recording","clip_id","episode_id","label"]].copy()
                part["prediction"] = model.predict(x)
                part["score"] = (model.decision_function(x) if hasattr(model,"decision_function")
                                 else model.predict_proba(x)[:,1])
                part["both_available"] = common[test]
                folds.append(part)
            if folds:
                oof = pd.concat(folds)
                predictions.append(oof.assign(modality=mode,model=name))
                for scope, subset in (("available",oof),("matched",oof[oof.both_available])):
                    groups = list(subset.groupby("participant_id")) + [("pooled",subset)]
                    for person, part in groups:
                        scores.append({"modality":mode,"model":name,"scope":scope,"participant":person,
                                       **metrics(part,part.prediction)})
            if name != "majority" and data.loc[available,"label"].nunique()==2:
                model = clone(estimator).fit(data.loc[available,columns],data.loc[available,"label"])
                bundles[f"{mode}_{name}"] = {"model":model,"features":columns}
            print(f"Completed {mode} {name}",flush=True)
    if not predictions:
        raise ValueError("No evaluable folds")
    oof = pd.concat(predictions,ignore_index=True)
    # Evaluate the fixed fallback rule using only each model's held-out predictions.
    routes = []
    for mode, mask in (("audiovisual",common),("visual",visible & ~audible),("audio",audible & ~visible)):
        ids = data.loc[mask,"clip_id"]
        routes.append(oof[(oof.modality==mode) & (oof.model=="logistic") & oof.clip_id.isin(ids)])
    routed = pd.concat(routes,ignore_index=True)
    if not routed.clip_id.is_unique:
        raise ValueError("Multiple fallback predictions for one window")
    routed["majority"] = -1
    for person, group in routed.groupby("participant_id"):
        training = data.loc[(audible|visible) & data.participant_id.ne(person),"label"]
        routed.loc[group.index,"majority"] = int(training.value_counts().sort_index().idxmax())
    for name,col in (("logistic","prediction"),("majority","majority")):
        for person,part in list(routed.groupby("participant_id"))+[("pooled",routed)]:
            scores.append({"modality":"routed","model":name,"scope":"available","participant":person,
                           **metrics(part,part[col])})
    routed.to_parquet(args.out/"routed_predictions.parquet",index=False)
    oof.to_parquet(args.out/"out_of_fold.parquet", index=False)
    pd.DataFrame(scores).to_csv(args.out/"metrics.csv",index=False)
    (args.out/"skipped.json").write_text(json.dumps(skips,indent=2))
    duration, = base.duration_sec.unique()
    provenance = {"versions":{name:version(name) for name in ("scikit-learn","numpy","pandas","opensmile","mediapipe")},
                  "manifest_sha256":hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                  "feature_sha256":{name:hashlib.sha256((args.features/f"{name}.parquet").read_bytes()).hexdigest()
                                    for name in ("audio","visual")}}
    joblib.dump({"estimators":bundles,"window_sec":float(duration),"stride_sec":args.stride,"provenance":provenance,
                 "face_fps":args.fps,"face_min_coverage":0.5,"audio_rate":16000,"audio_min_dbfs":-60,
                 "positive_label":1,"default_classifier":"logistic",
                 "route":["audiovisual","visual","audio","abstain"],
                 "training_manifest":str(args.manifest)},args.out/"models.joblib",compress=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest",type=Path,required=True)
    parser.add_argument("--features",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--stride",type=float,required=True)
    parser.add_argument("--fps",type=int,default=5)
    with threadpool_limits(limits=1):
        fit(parser.parse_args())
