"""CIFAR-10 data pipeline for Lab03."""

from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset, Subset
from torchvision import datasets, transforms

LAB_DIR = Path(__file__).resolve().parent
DATA_DIR = LAB_DIR / "data"

CLASS_NAMES = [
    "airplane", "automobile", "bird", "cat", "deer",
    "dog", "frog", "horse", "ship", "truck",
]
MEAN = (0.4914, 0.4822, 0.4465)
STD = (0.2470, 0.2435, 0.2616)
VAL_SIZE = 5000


def build_transforms():
    train_tf = transforms.Compose([
        transforms.RandomCrop(32, padding=4),
        transforms.RandomHorizontalFlip(),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    eval_tf = transforms.Compose([
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    return train_tf, eval_tf


class TransformSubset(Dataset):
    """Apply a transform to a subset of a base dataset (base has transform=None)."""

    def __init__(self, dataset, indices, transform):
        self.dataset = dataset
        self.indices = list(indices)
        self.transform = transform

    def __len__(self):
        return len(self.indices)

    def __getitem__(self, idx):
        image, label = self.dataset[self.indices[idx]]
        if self.transform is not None:
            image = self.transform(image)
        return image, label


def stratified_split(targets, val_size=VAL_SIZE, num_classes=10, seed=42):
    """Per-class stratified train/val split. Returns (train_idx, val_idx)."""
    targets = np.asarray(targets)
    rng = np.random.RandomState(seed)
    per_class = val_size // num_classes
    val_idx = []
    for c in range(num_classes):
        class_idx = np.where(targets == c)[0]
        rng.shuffle(class_idx)
        val_idx.extend(class_idx[:per_class].tolist())
    val_idx = np.array(sorted(val_idx), dtype=np.int64)
    train_idx = np.setdiff1d(np.arange(len(targets)), val_idx)
    return train_idx, val_idx


def get_datasets(data_dir=DATA_DIR, download=True):
    """Build train/val/test datasets. Val is a stratified 5000-image split."""
    data_dir = Path(data_dir)
    train_tf, eval_tf = build_transforms()

    base_train = datasets.CIFAR10(
        root=str(data_dir), train=True, download=download, transform=None
    )
    test_set = datasets.CIFAR10(
        root=str(data_dir), train=False, download=download, transform=eval_tf
    )

    train_idx, val_idx = stratified_split(base_train.targets)
    train_set = TransformSubset(base_train, train_idx, train_tf)
    val_set = TransformSubset(base_train, val_idx, eval_tf)
    return train_set, val_set, test_set


def get_dataloaders(data_dir=DATA_DIR, batch_size=128, num_workers=2,
                    limit_train=None, download=True):
    train_set, val_set, test_set = get_datasets(data_dir, download=download)

    if limit_train is not None and limit_train < len(train_set):
        train_set = Subset(train_set, range(limit_train))

    pin_memory = torch.cuda.is_available()
    persistent = num_workers > 0

    train_loader = DataLoader(
        train_set,
        batch_size=batch_size,
        shuffle=True,
        num_workers=num_workers,
        pin_memory=pin_memory,
        persistent_workers=persistent,
        drop_last=True,
    )
    val_loader = DataLoader(
        val_set,
        batch_size=batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=pin_memory,
        persistent_workers=persistent,
    )
    test_loader = DataLoader(
        test_set,
        batch_size=batch_size,
        shuffle=False,
        num_workers=num_workers,
        pin_memory=pin_memory,
        persistent_workers=persistent,
    )

    print(
        f"[DATA] train={len(train_set)} val={len(val_set)} test={len(test_set)} "
        f"batch_size={batch_size} num_workers={num_workers}"
    )
    return train_loader, val_loader, test_loader


if __name__ == "__main__":
    get_dataloaders(download=False)
