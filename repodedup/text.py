"""repo/task 文本归一化：把 owner/repo 拆成可检索的词。"""
from __future__ import annotations

import re

CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
SPLIT = re.compile(r"[^A-Za-z0-9]+")

# 常见后缀/前缀噪声，去掉后能对齐 scanpy / scanpy-python / ScanPy
NOISE_SUFFIX = ("py", "python", "r", "js", "rs", "cpp", "tool", "tools", "kit", "lib")
STOP = {"the", "and", "for", "with", "a", "an", "of", "to", "in", "on", "via", "based"}


def tokenize(text: str) -> list[str]:
    """owner/repo、camelCase、snake_case 统一拆成小写词。"""
    text = text.replace("/", " ").replace("\\", " ")
    text = CAMEL.sub(" ", text)
    parts = [p for p in SPLIT.split(text) if p]
    # ScanPy / scanPy 这类「驼峰断在语言后缀上」的情况，拼回去
    if len(parts) > 1 and parts[-1].lower() in ("py", "r", "js", "rs", "cpp"):
        parts = parts[:-2] + [parts[-2] + parts[-1]]
    out: list[str] = []
    for p in parts:
        p = p.lower()
        if not p or p in STOP or p in NOISE_SUFFIX:
            continue
        out.append(p)
    return out


def doc_text(repo: str, domain: str = "", datasets: list[str] | None = None,
             description: str = "", topics: str = "") -> str:
    """一个 repo 的检索文本：repo 路径 + 领域 + 数据集名 +（可选）仓库描述与 topics。

    description/topics 来自 `enrich.py`，没有时索引退化成「名字 + 领域」，
    语义通道基本失效——见 README「已知限制」。
    """
    bits = [repo]
    if domain:
        bits.append(domain)
    for d in datasets or []:
        bits.append(d.split("/")[-1])
    if description:
        bits.append(description)
    if topics:
        bits.append(topics)
    return " ".join(bits)
