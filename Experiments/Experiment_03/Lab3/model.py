"""VGG19 variants for CIFAR-10 (Lab03).

Provides:
  - vgg19            : standard VGG19 for 224x224 input (implemented, not trained)
  - vgg19_cifar_a    : full 16-conv VGG19, 3 pools, GAP head (BN)
  - vgg19_cifar_b    : first 4 conv blocks, 3 pools, GAP head (BN)
  - vgg19_cifar_c    : standard 5-block/5-pool VGG19 conv stack, original FC head, no BN
"""

from pathlib import Path

import torch
import torch.nn as nn

LAB_DIR = Path(__file__).resolve().parent
RESULTS_DIR = LAB_DIR / "results"

CFG_VGG19 = [
    64, 64, "M",
    128, 128, "M",
    256, 256, 256, 256, "M",
    512, 512, 512, 512, "M",
    512, 512, 512, 512, "M",
]

# block1-3 pooled, block4-5 not pooled -> 32x32 becomes 512x4x4
CFG_CIFAR_A = [
    64, 64, "M",
    128, 128, "M",
    256, 256, 256, 256, "M",
    512, 512, 512, 512,
    512, 512, 512, 512,
]

# 4 blocks, block1-3 pooled, block4 not pooled -> 512x4x4
CFG_CIFAR_B = [
    64, 64, "M",
    128, 128, "M",
    256, 256, 256, 256, "M",
    512, 512, 512, 512,
]


def make_layers(cfg, batch_norm=False):
    layers = []
    in_channels = 3
    for v in cfg:
        if v == "M":
            layers.append(nn.MaxPool2d(kernel_size=2, stride=2))
        else:
            conv = nn.Conv2d(in_channels, v, kernel_size=3, padding=1)
            if batch_norm:
                layers += [conv, nn.BatchNorm2d(v), nn.ReLU(inplace=True)]
            else:
                layers += [conv, nn.ReLU(inplace=True)]
            in_channels = v
    return nn.Sequential(*layers)


class VGG19(nn.Module):
    """Standard VGG19, expects 224x224 input. For reference only."""

    def __init__(self, num_classes=10):
        super().__init__()
        self.features = make_layers(CFG_VGG19, batch_norm=False)
        self.classifier = nn.Sequential(
            nn.Linear(512 * 7 * 7, 4096),
            nn.ReLU(inplace=True),
            nn.Dropout(0.5),
            nn.Linear(4096, 4096),
            nn.ReLU(inplace=True),
            nn.Dropout(0.5),
            nn.Linear(4096, num_classes),
        )

    def forward(self, x):
        x = self.features(x)
        x = torch.flatten(x, 1)
        return self.classifier(x)


class VGG19CIFAR_A(nn.Module):
    """Full 16-conv VGG19 core; pools only after blocks 1-3; GAP head."""

    def __init__(self, num_classes=10):
        super().__init__()
        self.features = make_layers(CFG_CIFAR_A, batch_norm=True)
        self.classifier = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Dropout(0.2),
            nn.Linear(512, num_classes),
        )

    def forward(self, x):
        x = self.features(x)
        return self.classifier(x)


class VGG19CIFAR_B(nn.Module):
    """First 4 conv blocks of VGG19; pools after blocks 1-3; GAP head."""

    def __init__(self, num_classes=10):
        super().__init__()
        self.features = make_layers(CFG_CIFAR_B, batch_norm=True)
        self.classifier = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Dropout(0.2),
            nn.Linear(512, num_classes),
        )

    def forward(self, x):
        x = self.features(x)
        return self.classifier(x)


class VGG19CIFAR_C(nn.Module):
    """Standard VGG19 conv stack (5 pools) + original FC head, no BatchNorm."""

    def __init__(self, num_classes=10):
        super().__init__()
        self.features = make_layers(CFG_VGG19, batch_norm=False)
        self.classifier = nn.Sequential(
            nn.Linear(512 * 1 * 1, 4096),
            nn.ReLU(inplace=True),
            nn.Dropout(0.5),
            nn.Linear(4096, 4096),
            nn.ReLU(inplace=True),
            nn.Dropout(0.5),
            nn.Linear(4096, num_classes),
        )
        # Without BatchNorm, PyTorch's default Conv2d init (kaiming_uniform with
        # a=sqrt(5)) makes activations vanish across 16 conv layers; the network
        # collapses to constant logits and cannot train. He init keeps the
        # signal variance stable for ReLU stacks. Structure is unchanged.
        for m in self.features.modules():
            if isinstance(m, nn.Conv2d):
                nn.init.kaiming_normal_(m.weight, mode="fan_in", nonlinearity="relu")
                if m.bias is not None:
                    nn.init.zeros_(m.bias)

    def forward(self, x):
        x = self.features(x)
        x = torch.flatten(x, 1)
        return self.classifier(x)


MODEL_NAMES = ("vgg19", "vgg19_cifar_a", "vgg19_cifar_b", "vgg19_cifar_c")
MODEL_REGISTRY = {
    "vgg19": VGG19,
    "vgg19_cifar_a": VGG19CIFAR_A,
    "vgg19_cifar_b": VGG19CIFAR_B,
    "vgg19_cifar_c": VGG19CIFAR_C,
}


def count_parameters(model):
    total = sum(p.numel() for p in model.parameters())
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    return total, trainable


def get_model(name):
    """Factory. Prints parameter counts on every instantiation."""
    name = name.lower()
    if name not in MODEL_REGISTRY:
        raise ValueError(f"Unknown model '{name}'. Choose from {MODEL_NAMES}")
    model = MODEL_REGISTRY[name]()
    total, trainable = count_parameters(model)
    print(f"[MODEL] {name}: total_params={total:,} trainable_params={trainable:,}")
    return model


def write_model_summary(path=None, names=MODEL_NAMES):
    """Instantiate each model once and write a parameter summary table."""
    path = Path(path) if path else RESULTS_DIR / "model_summary.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "model,total_params,trainable_params",
    ]
    for name in names:
        model = MODEL_REGISTRY[name]()
        total, trainable = count_parameters(model)
        lines.append(f"{name},{total},{trainable}")
        del model
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[MODEL] summary written to {path}")
    return path


if __name__ == "__main__":
    write_model_summary()
