"""Re-evaluate int8 from saved checkpoints with the current calibrate(); never touches recorded runs.

Usage (inside ~/venvs/sparsity-acc):
  reeval_int8.py runs/<run dir> [runs/<run dir> ...]
For each run writes reeval/<YYYYMMDD-HHMMSS>-<run name>/ with run.info, train.log, result.json, SHA256SUMS, DONE.
Stops (exit 1) if the re-evaluated fp32 differs from the run's recorded fp32, or on any N:M violation.
"""

import argparse
import datetime
import hashlib
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATTERNS = {"dense": None, "2:4": (2, 4), "4:8": (4, 8), "8:16": (8, 16),
            "1:4": (1, 4), "2:8": (2, 8), "4:16": (4, 16)}


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def git(*a):
    return subprocess.run(["git", "-C", str(HERE), *a], capture_output=True, text=True, check=True).stdout.strip()


def reeval_one(src, tok, train_data, val_data, A, torch, transformers, datasets):
    src = Path(src).resolve()
    if not (src / "DONE").is_file():
        sys.exit(f"reeval_int8.py: {src}: no DONE")
    old = json.loads((src / "result.json").read_text())
    ckpt = old.get("checkpoint")
    if not ckpt or not (Path(ckpt) / "model.safetensors").is_file():
        sys.exit(f"reeval_int8.py: {src}: no checkpoint ({ckpt})")
    pattern, seed = old["pattern"], old["seed"]
    nm = PATTERNS[pattern]
    run = HERE / "reeval" / f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{src.name}"
    run.mkdir(parents=True, exist_ok=False)
    logf = open(run / "train.log", "w", buffering=1)

    def log(msg):
        line = f"[{datetime.datetime.now():%H:%M:%S}] {msg}"
        print(line, flush=True)
        logf.write(line + "\n")

    info = {
        "model": A.MODEL_NAME, "task": A.TASK, "pattern": pattern, "seed": seed, "max_steps": None,
        "source_run": str(src), "checkpoint": ckpt,
        "checkpoint_sha256": sha256(Path(ckpt) / "model.safetensors"),
        "git_head": git("rev-parse", "HEAD"),
        "git_dirty_accuracy_dir": git("status", "--porcelain", ".").splitlines(),
        "script_sha256": {f: sha256(HERE / f) for f in ("nm_acc.py", "reeval_int8.py")},
        "python": sys.version.split()[0], "platform": platform.platform(), "torch": torch.__version__,
        "transformers": transformers.__version__, "datasets": datasets.__version__, "argv": sys.argv,
    }
    (run / "run.info").write_text(json.dumps(info, indent=2) + "\n")
    log(f"reeval dir {run} source {src}")
    log("run.info " + json.dumps(info))

    from transformers import AutoModelForSequenceClassification
    model = AutoModelForSequenceClassification.from_pretrained(ckpt, num_labels=2)
    log(f"loaded model from {ckpt}")
    pct_kept = 1.0
    if nm is not None:
        cnt, pct_kept = A.verify_nm(model, *nm)
        log(f"nm verify after retrain {pattern}: layers={cnt} kept_frac={pct_kept:.6f} OK")

    res = {"model": A.MODEL_NAME, "task": A.TASK, "pattern": pattern, "seed": seed, "pct_kept": pct_kept,
           "epochs": old["epochs"], "max_steps": None, "source_run": str(src), "reeval": True,
           "recorded_eval": old["eval"], "eval": {}}
    r = A.evaluate(model, val_data, tok.pad_token_id)
    res["eval"]["fp32"] = r
    log(f"RESULT precision=fp32 pattern={pattern} seed={seed} "
        f"accuracy={r['accuracy']:.6f} f1={r['f1']:.6f} n={r['n']}")
    rec = old["eval"]["fp32"]
    if r["accuracy"] != rec["accuracy"] or r["f1"] != rec["f1"]:
        log(f"FP32 MISMATCH recorded {rec} reevaluated {r}")
        sys.exit(f"reeval_int8.py: {src.name}: fp32 does not match recorded result ({rec} vs {r}); "
                 f"stopping, {run} left incomplete")
    log("fp32 matches recorded result.json exactly")

    g = torch.Generator().manual_seed(1000 + seed)
    calib_idx = torch.randperm(len(train_data), generator=g)[:A.HPARAMS["calib_examples"]].tolist()
    amax = A.calibrate(model, [train_data[i] for i in calib_idx], tok.pad_token_id)
    A.quantize_int8(model, amax)
    cnt = A.verify_nm_int8(model, *(nm or (1, 1)))
    log(f"int8 quantized layers={cnt} calib_examples={len(calib_idx)}")
    r = A.evaluate(model, val_data, tok.pad_token_id)
    res["eval"]["int8"] = r
    log(f"RESULT precision=int8 pattern={pattern} seed={seed} "
        f"accuracy={r['accuracy']:.6f} f1={r['f1']:.6f} n={r['n']}")
    log(f"old int8 accuracy={old['eval']['int8']['accuracy']:.6f} (source result.json)")

    (run / "result.json").write_text(json.dumps(res, indent=2) + "\n")
    log("DONE")
    logf.close()
    (run / "SHA256SUMS").write_text(
        "".join(f"{sha256(run / f)}  {f}\n" for f in ("run.info", "train.log", "result.json")))
    (run / "DONE").write_text("ok\n")
    print(run)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", help="recorded run dirs (with a checkpoint)")
    ap.add_argument("--threads", type=int, default=8)
    args = ap.parse_args()

    import torch
    import transformers
    import datasets
    import nm_acc as A
    from transformers import AutoTokenizer

    torch.set_num_threads(args.threads)
    tok = AutoTokenizer.from_pretrained(A.MODEL_NAME)
    train_data, val_data = A.load_data(tok)
    for src in args.runs:
        t0 = time.time()
        reeval_one(src, tok, train_data, val_data, A, torch, transformers, datasets)
        print(f"reeval_int8.py: {src} took {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
