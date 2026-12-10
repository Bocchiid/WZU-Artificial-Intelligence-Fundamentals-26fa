# Lab03：CIFAR-10 上的 VGG19 结构实验

## 环境

Python 3.10+。PyTorch 按本机 CUDA 版本从 pytorch.org 安装，然后：

```bash
pip install -r requirements.txt
```

## 复现训练

三个模型分别训练 30 轮。`--out-dir` 必须写成 `runs/A`、`runs/B`、`runs/C`，`evaluate.py --all`
按这个目录名找权重和日志。

```bash
python train.py --model vgg19_cifar_a --epochs 30 --out-dir runs/A
python train.py --model vgg19_cifar_b --epochs 30 --out-dir runs/B
python train.py --model vgg19_cifar_c --epochs 30 --lr 1e-4 --out-dir runs/C
```

C 使用 `lr=1e-4`；用默认的 `1e-3` 会因无 BN 的 16 层卷积堆叠而塌缩。
首次运行会自动把 CIFAR-10 下载到 `Lab3/data/`。

## 评估

```bash
python evaluate.py --all
```

脚本会输出测试准确率、混淆矩阵和分类报告到 `results/`。数据不存在时会自动下载；
训练日志优先读 `runs/<exp>/metrics.csv`，没有则回退到 `results/training/<exp>/metrics.csv`。

## 预测单张/多张图片

```bash
python predict.py --image predict_images/external_selected --ckpt runs/B/best.pth
```

结果写到 `results/predictions/`。

## 权重

仓库不包含三个 `best.pth`（共约 266 MB），放在 Release 附件中。使用时下载后放到
`runs/A/best.pth`、`runs/B/best.pth`、`runs/C/best.pth`，或通过 `--ckpt` 指定路径。

## 目录

- `data.py`：CIFAR-10 下载、分层划分、预处理
- `model.py`：VGG19 及 A/B/C 三种改造
- `train.py`：训练、验证、保存权重和日志
- `evaluate.py`：测试集评估与汇总
- `predict.py`：外部图片推理
- `results/`：已跑出的评估结果、预测结果和训练日志
- `predict_images/external_selected/`：10 张外部验证图片及来源
