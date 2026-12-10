"""Predict CIFAR-10 class for one image or a directory of images."""

import argparse
import json
from pathlib import Path

import torch
from PIL import Image
from torchvision import transforms

from model import LAB_DIR, get_model

RUNS_DIR = LAB_DIR / "runs"
PRED_DIR = LAB_DIR / "results" / "predictions"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def parse_args():
    parser = argparse.ArgumentParser(description="Predict CIFAR-10 class for images")
    parser.add_argument("--image", required=True, help="image file or directory")
    parser.add_argument("--ckpt", default=str(RUNS_DIR / "A" / "best.pth"))
    parser.add_argument("--topk", type=int, default=3)
    parser.add_argument("--out-dir", default=str(PRED_DIR))
    return parser.parse_args()


def build_transform(mean, std):
    return transforms.Compose([
        transforms.Resize(36, interpolation=transforms.InterpolationMode.BICUBIC),
        transforms.CenterCrop(32),
        transforms.ToTensor(),
        transforms.Normalize(mean, std),
    ])


@torch.no_grad()
def predict_one(path, model, transform, class_names, device, topk):
    image = Image.open(path).convert("RGB")
    tensor = transform(image).unsqueeze(0).to(device)
    probs = torch.softmax(model(tensor), dim=1)[0].cpu()
    values, indices = probs.topk(min(topk, len(class_names)))
    top = [
        {"class": class_names[i], "index": int(i), "prob": float(v)}
        for v, i in zip(values, indices)
    ]
    return {
        "image": str(path),
        "predicted_class": top[0]["class"],
        "predicted_index": top[0]["index"],
        "confidence": top[0]["prob"],
        "topk": top,
        "low_confidence": top[0]["prob"] < 0.5,
    }


def main():
    args = parse_args()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ckpt = torch.load(args.ckpt, map_location="cpu", weights_only=False)
    model = get_model(ckpt["model_name"])
    model.load_state_dict(ckpt["model_state"])
    model.to(device).eval()

    class_names = ckpt.get("class_names", [str(i) for i in range(10)])
    mean = ckpt.get("normalize_mean", (0.4914, 0.4822, 0.4465))
    std = ckpt.get("normalize_std", (0.2470, 0.2435, 0.2616))
    transform = build_transform(mean, std)

    image_path = Path(args.image)
    if image_path.is_dir():
        files = sorted(p for p in image_path.iterdir() if p.suffix.lower() in IMAGE_EXTS)
        if not files:
            raise FileNotFoundError(f"No image files in {image_path}")
    elif image_path.is_file():
        files = [image_path]
    else:
        raise FileNotFoundError(f"Image not found: {image_path}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for path in files:
        result = predict_one(path, model, transform, class_names, device, args.topk)
        result["ckpt"] = str(args.ckpt)
        result["model"] = ckpt["model_name"]
        out_path = out_dir / f"{path.stem}_pred.json"
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

        topk_str = ", ".join(f"{t['class']}={t['prob']:.4f}" for t in result["topk"])
        print(f"[PREDICT] {path} -> {result['predicted_class']} "
              f"(p={result['confidence']:.4f}) | top{args.topk}: {topk_str}")
        if result["low_confidence"]:
            print("[PREDICT] low confidence (<0.5): image may not belong to the 10 CIFAR-10 classes")
        print(f"[PREDICT] saved {out_path}")


if __name__ == "__main__":
    main()
