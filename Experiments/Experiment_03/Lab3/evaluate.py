"""Evaluate trained models on the CIFAR-10 test set."""

import argparse
import csv
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import classification_report, confusion_matrix

from data import CLASS_NAMES, DATA_DIR, get_dataloaders
from model import LAB_DIR, count_parameters, get_model

RUNS_DIR = LAB_DIR / "runs"
RESULTS_DIR = LAB_DIR / "results"
EXPERIMENTS = ("A", "B", "C")


def parse_args():
    parser = argparse.ArgumentParser(description="Evaluate CIFAR-10 models")
    parser.add_argument("--exp", default="A", help="A | B | C")
    parser.add_argument("--ckpt", default=None, help="checkpoint path; default runs/<exp>/best.pth")
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--all", action="store_true", help="evaluate A, B, C and build summary.csv")
    return parser.parse_args()


def load_model(ckpt_path, device):
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    model_name = ckpt["model_name"]
    model = get_model(model_name)
    model.load_state_dict(ckpt["model_state"])
    model.to(device).eval()
    return model, ckpt


@torch.no_grad()
def evaluate(model, loader, device):
    all_preds = []
    all_targets = []
    for images, targets in loader:
        images = images.to(device, non_blocking=True)
        logits = model(images)
        all_preds.append(logits.argmax(dim=1).cpu().numpy())
        all_targets.append(targets.numpy())
    preds = np.concatenate(all_preds)
    targets = np.concatenate(all_targets)
    return preds, targets


def evaluate_one(exp, ckpt_path, data_dir, batch_size, num_workers, device):
    ckpt_path = Path(ckpt_path)
    if not ckpt_path.exists():
        print(f"[EVAL] skip {exp}: {ckpt_path} not found")
        return None

    model, ckpt = load_model(ckpt_path, device)
    total_params, _ = count_parameters(model)
    _, _, test_loader = get_dataloaders(
        data_dir=data_dir, batch_size=batch_size, num_workers=num_workers, download=True
    )
    preds, targets = evaluate(model, test_loader, device)

    test_acc = float((preds == targets).mean())
    cm = confusion_matrix(targets, preds, labels=list(range(len(CLASS_NAMES))))
    per_class_acc = {}
    for i, name in enumerate(CLASS_NAMES):
        support = int((targets == i).sum())
        correct = int(((targets == i) & (preds == i)).sum())
        per_class_acc[name] = correct / support if support else 0.0

    out_dir = RESULTS_DIR / exp
    out_dir.mkdir(parents=True, exist_ok=True)
    np.save(out_dir / "confusion_matrix.npy", cm)
    with (out_dir / "confusion_matrix.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["true\\pred"] + CLASS_NAMES)
        for name, row in zip(CLASS_NAMES, cm):
            writer.writerow([name] + row.tolist())
    (out_dir / "classification_report.txt").write_text(
        classification_report(targets, preds, target_names=CLASS_NAMES, digits=4, zero_division=0),
        encoding="utf-8",
    )

    worst_class = min(per_class_acc, key=per_class_acc.get)
    test_metrics = {
        "exp": exp,
        "model": ckpt["model_name"],
        "ckpt": str(ckpt_path),
        "test_acc": test_acc,
        "per_class_acc": per_class_acc,
        "worst_class": worst_class,
        "worst_class_acc": per_class_acc[worst_class],
        "params": total_params,
        "epoch": ckpt.get("epoch"),
        "best_val_acc": ckpt.get("val_acc"),
        "batch_size": batch_size,
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    (out_dir / "test_metrics.json").write_text(
        json.dumps(test_metrics, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(
        f"[EVAL] {exp} model={ckpt['model_name']} test_acc={test_acc:.4f} "
        f"worst={worst_class}({per_class_acc[worst_class]:.4f}) params={total_params:,}"
    )
    return test_metrics


def read_run_metrics(exp):
    path = RUNS_DIR / exp / "metrics.csv"
    if not path.exists():
        # Released weights do not include training logs; the archived copies
        # under results/training keep evaluate.py --all usable without retraining.
        path = RESULTS_DIR / "training" / exp / "metrics.csv"
    if not path.exists():
        return None
    epochs = 0
    train_time = 0.0
    best_val = 0.0
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            epochs += 1
            train_time += float(row["epoch_time_sec"])
            best_val = max(best_val, float(row["val_acc"]))
    return {"epochs": epochs, "train_time_min": train_time / 60.0, "best_val_acc": best_val}


def write_summary(results):
    path = RESULTS_DIR / "summary.csv"
    rows = []
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    for exp, metrics in results:
        run = read_run_metrics(exp)
        if metrics is None or run is None:
            continue
        rows.append({
            "model": metrics["model"],
            "params": metrics["params"],
            "epochs": run["epochs"],
            "train_time_min": round(run["train_time_min"], 2),
            "best_val_acc": round(run["best_val_acc"], 6),
            "test_acc": round(metrics["test_acc"], 6),
            "worst_class": metrics["worst_class"],
            "worst_class_acc": round(metrics["worst_class_acc"], 6),
            "batch_size": metrics["batch_size"],
            "gpu": gpu,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })
    if not rows:
        print("[SUMMARY] nothing to write")
        return None
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"[SUMMARY] wrote {path} ({len(rows)} rows)")
    return path


def main():
    args = parse_args()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"[EVAL] device={device}")

    if args.all:
        results = []
        for exp in EXPERIMENTS:
            ckpt = RUNS_DIR / exp / "best.pth"
            results.append((exp, evaluate_one(
                exp, ckpt, args.data_dir, args.batch_size, args.num_workers, device
            )))
        write_summary(results)
    else:
        ckpt = args.ckpt or (RUNS_DIR / args.exp / "best.pth")
        evaluate_one(args.exp, ckpt, args.data_dir, args.batch_size, args.num_workers, device)


if __name__ == "__main__":
    main()
