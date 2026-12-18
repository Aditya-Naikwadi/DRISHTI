"""Optional offline PyTorch comparison against an explicitly provided JSON dataset."""

import argparse
import importlib
import json
from pathlib import Path
from sklearn.feature_extraction.text import TfidfVectorizer


def _load_torch():
    try:
        return importlib.import_module("torch")
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "PyTorch is optional and not installed in this environment.\n"
            "Install CPU PyTorch separately to run this offline script:\n"
            "  uv pip install --python .venv\\Scripts\\python.exe torch --index-url https://download.pytorch.org/whl/cpu"
        ) from exc


def run(dataset_path: Path):
    torch = _load_torch()
    docs = json.loads(dataset_path.read_text(encoding="utf8"))
    train = [(text, tag) for tag, examples in docs["training"].items() for text in examples]
    classes = sorted({tag for _, tag in train})
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    x_np = vec.fit_transform([t for t, _ in train]).toarray()

    torch.set_num_threads(1)
    torch.manual_seed(24)
    x = torch.tensor(x_np, dtype=torch.float32)
    y = torch.tensor([classes.index(c) for _, c in train])
    net = torch.nn.Sequential(
        torch.nn.Linear(x.shape[1], 32),
        torch.nn.ReLU(),
        torch.nn.Linear(32, len(classes)),
    )
    opt = torch.optim.Adam(net.parameters(), lr=0.01)
    for _ in range(60):
        opt.zero_grad()
        loss = torch.nn.functional.cross_entropy(net(x), y)
        loss.backward()
        opt.step()
    net.eval()
    with torch.no_grad():
        for split in ("holdout", "challenge"):
            if split not in docs:
                continue
            expected, texts = zip(*docs[split])
            feats = torch.tensor(vec.transform(texts).toarray(), dtype=torch.float32)
            guesses = [classes[i] for i in net(feats).argmax(1).tolist()]
            print(split, sum(a == b for a, b in zip(expected, guesses)), "of", len(texts))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", type=Path, required=True, help="Path to labeled JSON dataset")
    run(p.parse_args().dataset)
