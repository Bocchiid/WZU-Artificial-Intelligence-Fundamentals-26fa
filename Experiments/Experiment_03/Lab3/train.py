"""Training script for Lab03 CIFAR-10 VGG19 experiments."""

import argparse
import csv
import gc
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

from data import CLASS_NAMES, DATA_DIR, MEAN, STD, get_dataloaders
from model import LAB_DIR, count_parameters, get_model

RUNS_DIR = LAB_DIR / "runs"
RESULTS_DIR = LAB_DIR / "results"


def parse_args():
    parser = argparse.ArgumentParser(description="Train VGG19 variants on CIFAR-10")
    parser.add_argument("--model", required=True, help="vgg19 | vgg19_cifar_a | vgg19_cifar_b | vgg19_cifar_c")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=5e-4)
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--amp", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--num-workers", type=int, default=2)
    parser.add_argument("--limit-train", type=int, default=None)
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--patience", type=int, default=8)
    parser.add_argument("--resume", nargs="?", const="auto", default=None)
    return parser.parse_args()


def set_seed(seed):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def make_autocast(enabled):
    return torch.amp.autocast("cuda", enabled=enabled)


def make_scaler(enabled):
    try:
        return torch.amp.GradScaler("cuda", enabled=enabled)
    except (TypeError, AttributeError):
        return torch.cuda.amp.GradScaler(enabled=enabled)


def accuracy(logits, targets):
    return (logits.argmax(dim=1) == targets).sum().item()


def train_one_epoch(model, loader, criterion, optimizer, scaler, device, amp):
    model.train()
    total_loss = 0.0
    total_correct = 0
    total_samples = 0
    for images, targets in loader:
        images = images.to(device, non_blocking=True)
        targets = targets.to(device, non_blocking=True)
        optimizer.zero_grad(set_to_none=True)
        with make_autocast(amp):
            logits = model(images)
            loss = criterion(logits, targets)
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()

        batch_size = targets.size(0)
        total_loss += loss.item() * batch_size
        total_correct += accuracy(logits.detach(), targets)
        total_samples += batch_size
    return total_loss / total_samples, total_correct / total_samples


@torch.no_grad()
def validate(model, loader, criterion, device, amp):
    model.eval()
    total_loss = 0.0
    total_correct = 0
    total_samples = 0
    for images, targets in loader:
        images = images.to(device, non_blocking=True)
        targets = targets.to(device, non_blocking=True)
        with make_autocast(amp):
            logits = model(images)
            loss = criterion(logits, targets)
        batch_size = targets.size(0)
        total_loss += loss.item() * batch_size
        total_correct += accuracy(logits, targets)
        total_samples += batch_size
    return total_loss / total_samples, total_correct / total_samples


def save_checkpoint(path, model, args, total_params, val_acc, best_val_acc, epoch,
                    optimizer=None, scheduler=None):
    """Save a checkpoint.

    best.pth omits optimizer/scheduler state: those are only needed to resume,
    and keeping a second full AdamW state doubles checkpoint size and the
    transient memory used during serialization.
    """
    payload = {
        "model_state": model.state_dict(),
        "model_name": args.model,
        "class_names": CLASS_NAMES,
        "normalize_mean": MEAN,
        "normalize_std": STD,
        "val_acc": val_acc,
        "best_val_acc": best_val_acc,
        "epoch": epoch,
        "params": total_params,
        "args": vars(args),
    }
    if optimizer is not None:
        payload["optimizer"] = optimizer.state_dict()
    if scheduler is not None:
        payload["scheduler"] = scheduler.state_dict()
    torch.save(payload, path)
    del payload
    gc.collect()


def update_model_summary(name, total, trainable):
    path = RESULTS_DIR / "model_summary.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = {}
    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines()
        header = lines[0] if lines else "model,total_params,trainable_params"
        for line in lines[1:]:
            parts = line.split(",")
            if len(parts) == 3:
                rows[parts[0]] = parts[1:]
    else:
        header = "model,total_params,trainable_params"
    rows[name] = [str(total), str(trainable)]
    out = [header] + [f"{k},{v[0]},{v[1]}" for k, v in rows.items()]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main():
    args = parse_args()
    set_seed(args.seed)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cuda":
        torch.backends.cudnn.benchmark = True
        gpu_name = torch.cuda.get_device_name(0)
        gpu_mem_total = torch.cuda.get_device_properties(0).total_memory / 1024 ** 2
        print(f"[ENV] GPU={gpu_name} total_mem={gpu_mem_total:.0f}MB torch={torch.__version__} cuda={torch.version.cuda}")
    else:
        print("[ENV] CUDA not available, training on CPU")
    amp = args.amp if args.amp is not None else (device.type == "cuda")

    out_dir = Path(args.out_dir) if args.out_dir else RUNS_DIR / args.model
    out_dir.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "metrics.csv"

    train_loader, val_loader, _ = get_dataloaders(
        data_dir=args.data_dir,
        batch_size=args.batch_size,
        num_workers=args.num_workers,
        limit_train=args.limit_train,
    )

    model = get_model(args.model)
    total_params, trainable_params = count_parameters(model)
    update_model_summary(args.model, total_params, trainable_params)
    model.to(device)
    print(
        f"[TRAIN] model={args.model} params={total_params:,} epochs={args.epochs} "
        f"batch={args.batch_size} lr={args.lr} wd={args.weight_decay} amp={amp} "
        f"train_batches={len(train_loader)} val_batches={len(val_loader)}"
    )

    criterion = nn.CrossEntropyLoss(label_smoothing=0.1)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=args.weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs, eta_min=1e-5)
    scaler = make_scaler(amp)

    start_epoch = 1
    best_val_acc = 0.0
    best_epoch = 0
    if args.resume:
        ckpt_path = out_dir / "last.pth" if args.resume == "auto" else Path(args.resume)
        ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
        model.load_state_dict(ckpt["model_state"])
        if "optimizer" in ckpt:
            optimizer.load_state_dict(ckpt["optimizer"])
        if "scheduler" in ckpt:
            scheduler.load_state_dict(ckpt["scheduler"])
        start_epoch = int(ckpt.get("epoch", 0)) + 1
        best_val_acc = float(ckpt.get("val_acc", 0.0))
        best_epoch = int(ckpt.get("epoch", 0))
        print(f"[RESUME] from {ckpt_path} epoch={start_epoch - 1} best_val_acc={best_val_acc:.4f}")
        del ckpt
        gc.collect()

    mode = "a" if args.resume and metrics_path.exists() else "w"
    metrics_file = metrics_path.open(mode, newline="", encoding="utf-8")
    writer = csv.writer(metrics_file)
    if mode == "w":
        writer.writerow(["epoch", "train_loss", "train_acc", "val_loss", "val_acc",
                         "lr", "epoch_time_sec", "gpu_mem_mb"])

    patience_counter = 0
    epoch = start_epoch - 1
    started = time.time()
    try:
        for epoch in range(start_epoch, args.epochs + 1):
            epoch_start = time.time()
            if device.type == "cuda":
                torch.cuda.reset_peak_memory_stats()
            lr = optimizer.param_groups[0]["lr"]

            train_loss, train_acc = train_one_epoch(
                model, train_loader, criterion, optimizer, scaler, device, amp
            )
            val_loss, val_acc = validate(model, val_loader, criterion, device, amp)
            scheduler.step()

            epoch_time = time.time() - epoch_start
            gpu_mem = (
                torch.cuda.max_memory_allocated() / 1024 ** 2
                if device.type == "cuda" else 0.0
            )
            print(
                f"Epoch {epoch}/{args.epochs} | train_loss={train_loss:.4f} | "
                f"train_acc={train_acc:.4f} | val_loss={val_loss:.4f} | "
                f"val_acc={val_acc:.4f} | time={epoch_time:.1f}s | gpu={gpu_mem:.0f}MB"
            )
            writer.writerow([epoch, f"{train_loss:.6f}", f"{train_acc:.6f}",
                             f"{val_loss:.6f}", f"{val_acc:.6f}", f"{lr:.8f}",
                             f"{epoch_time:.3f}", f"{gpu_mem:.1f}"])
            metrics_file.flush()

            improved = val_acc > best_val_acc
            if improved:
                best_val_acc = val_acc
                best_epoch = epoch
                patience_counter = 0
            else:
                patience_counter += 1

            save_checkpoint(
                out_dir / "last.pth", model, args, total_params, val_acc,
                best_val_acc, epoch, optimizer, scheduler,
            )
            if improved:
                save_checkpoint(
                    out_dir / "best.pth", model, args, total_params, val_acc,
                    best_val_acc, epoch,
                )
                print(f"[SAVE] best.pth at epoch {epoch} val_acc={val_acc:.4f}")

            if patience_counter >= args.patience:
                print(f"[EARLY STOP] no improvement for {args.patience} epochs")
                break
    finally:
        metrics_file.close()

    elapsed = time.time() - started
    if args.benchmark:
        train_count = len(train_loader.dataset)
        full_epoch_est = elapsed / max(1, epoch) * (50000.0 / train_count)
        print(
            f"[BENCH] train_images={train_count} epochs_run={epoch - start_epoch + 1} "
            f"elapsed={elapsed:.1f}s est_full_epoch={full_epoch_est:.1f}s "
            f"est_total_for_{args.epochs}ep={full_epoch_est * args.epochs / 60:.1f}min"
        )
    print(
        f"[DONE] model={args.model} best_epoch={best_epoch} best_val_acc={best_val_acc:.4f} "
        f"total_time={elapsed / 60:.2f}min out_dir={out_dir}"
    )
    (out_dir / "run_info.json").write_text(
        json.dumps({
            "model": args.model,
            "params": total_params,
            "best_epoch": best_epoch,
            "best_val_acc": best_val_acc,
            "total_time_sec": elapsed,
            "args": vars(args),
        }, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
