"""混合索引：BM25（关键词）+ LSA 稠密向量 + 名称匹配，加权融合。

设计取舍见 README：精确去重永远先走 (repo, PR) 主键，
混合检索只负责「这个 repo 是不是某个已采仓库的改名 / fork / 同族」这类模糊判定。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from .text import doc_text, tokenize

DIM = 128
W_REPO = (0.30, 0.25, 0.45)   # 查询像仓库名：名字为主
W_TEXT = (0.30, 0.45, 0.25)   # 查询是描述性文字：向量为主


def _tfidf_fit(texts: list[str]):
    vect = TfidfVectorizer(
        tokenizer=tokenize,
        lowercase=False,
        token_pattern=None,
        sublinear_tf=True,
        min_df=1,
    )
    X = vect.fit_transform(texts)
    return vect, X


class BM25:
    def __init__(self, tf: np.ndarray, idf: np.ndarray, doc_len: np.ndarray, vocab: dict[str, int],
                 k1: float = 1.5, b: float = 0.75):
        self.tf, self.idf, self.doc_len, self.vocab = tf, idf, doc_len, vocab
        self.k1, self.b = k1, b
        self.avg_len = float(doc_len.mean()) if len(doc_len) else 0.0
        self.n_docs = tf.shape[0]

    @classmethod
    def build(cls, tokenized: list[list[str]]) -> "BM25":
        vocab: dict[str, int] = {}
        rows, cols, vals, lens = [], [], [], []
        for i, toks in enumerate(tokenized):
            lens.append(len(toks))
            tf: dict[int, int] = {}
            for t in toks:
                j = vocab.setdefault(t, len(vocab))
                tf[j] = tf.get(j, 0) + 1
            for j, c in tf.items():
                rows.append(i)
                cols.append(j)
                vals.append(c)
        n = len(tokenized)
        tf_mat = np.zeros((n, max(1, len(vocab))), dtype=np.float64)
        for r, c, v in zip(rows, cols, vals):
            tf_mat[r, c] = v
        df = (tf_mat > 0).sum(axis=0).astype(np.float64)
        idf = np.log(1 + (n - df + 0.5) / (df + 0.5))
        return cls(tf_mat, idf, np.array(lens, dtype=np.float64), vocab)

    def scores(self, tokens: set[str]) -> np.ndarray:
        idx = [self.vocab[t] for t in tokens if t in self.vocab]
        if not idx:
            return np.zeros(self.n_docs)
        tf = self.tf[:, idx]
        denom = tf + self.k1 * (1 - self.b + self.b * self.doc_len[:, None] / (self.avg_len or 1))
        return ((tf * (self.k1 + 1) / np.where(denom == 0, 1, denom)) * self.idf[idx]).sum(axis=1)


class HybridIndex:
    """三路打分：BM25 / LSA 余弦 / repo 名 token 匹配。"""

    def __init__(self, repos, bm25, vocab, idf, components, dense):
        self.repos = repos
        self.bm25 = bm25
        self.vocab = vocab
        self.idf = idf
        self.components = components  # (V, DIM)
        self.dense = dense            # (N, DIM) L2 归一
        self.id_of = {r["repo"].lower(): i for i, r in enumerate(repos)}
        self.repo_tokens = [set(tokenize(r["repo"].split("/")[-1])) for r in repos]

    # ---------- 建索引 ----------
    @classmethod
    def build(cls, repos: list[dict]) -> "HybridIndex":
        texts = [
            doc_text(r["repo"], r.get("primary_domain", ""), r.get("datasets", "").split(";"),
                     r.get("description", ""), r.get("topics", ""))
            for r in repos
        ]
        vect, X = _tfidf_fit(texts)
        dim = min(DIM, max(2, min(X.shape) - 1))
        svd = TruncatedSVD(n_components=dim, random_state=42)
        dense = normalize(svd.fit_transform(X)).astype(np.float32)
        order = np.argsort(vect.get_feature_names_out())
        vocab = {t: i for i, t in enumerate(np.array(vect.get_feature_names_out())[order])}
        idf = np.asarray(vect.idf_)[order]
        comps = svd.components_[:, order].T.astype(np.float32)  # (V, DIM) 按 vocab 下标对齐
        bm25 = BM25.build([tokenize(t) for t in texts])
        return cls(repos, bm25, vocab, idf, comps, dense)

    # ---------- 查询 ----------
    def _dense_query(self, tokens: set[str]) -> np.ndarray:
        idx = [self.vocab[t] for t in sorted(tokens) if t in self.vocab]
        if not idx:
            return np.zeros(self.dense.shape[1], dtype=np.float32)
        v = np.zeros(len(self.vocab), dtype=np.float32)
        v[idx] = 1.0 * self.idf[idx]
        v /= (np.linalg.norm(v) or 1.0)
        q = v @ self.components
        return q / (np.linalg.norm(q) or 1.0)

    def _name_scores(self, query_repo: str | None, tokens: set[str]) -> np.ndarray:
        n = len(self.repos)
        out = np.zeros(n)
        if not tokens:
            return out
        q = set(tokenize(query_repo.split("/")[-1])) if query_repo else set(tokens)
        for i, rt in enumerate(self.repo_tokens):
            if not rt:
                continue
            if q == rt:
                out[i] = 1.0
                if query_repo and self.repos[i]["repo"].lower() == query_repo.lower():
                    out[i] = 2.0
                continue
            inter = len(q & rt)
            if inter:
                out[i] = inter / len(q | rt)
            if query_repo and self.repos[i]["repo"].lower() == query_repo.lower():
                out[i] = 1.0 + out[i]
        return out

    def search(self, query: str, k: int = 5, mode: str = "hybrid") -> list[dict]:
        repo_like = bool("/" in query) and " " not in query.strip()
        tokens = set(tokenize(query))
        glue = "".join(ch for ch in query.lower() if ch.isalnum())
        if len(glue) > 2:                          # pyDESeq2 → pydeseq2
            tokens.add(glue)
        lex = self.bm25.scores(tokens)
        den = self.dense @ self._dense_query(tokens)
        name = self._name_scores(query if repo_like else None, tokens)

        if mode == "lexical":
            fused = lex
        elif mode == "dense":
            fused = den
        elif mode == "name":
            fused = name
        else:
            mx = lex.max() or 1.0
            wl, wd, wn = W_REPO if (repo_like or len(tokens) <= 2) else W_TEXT
            fused = wl * (lex / mx) + wd * den + wn * name
        order = np.argsort(-fused)[:k]
        out = []
        for i in order:
            r = dict(self.repos[i])
            r.update(score=float(fused[i]), lexical=float(lex[i]), dense=float(den[i]), name=float(name[i]))
            out.append(r)
        return out

    # ---------- 持久化 ----------
    def save(self, out: Path) -> None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "repos.json").write_text(json.dumps(self.repos, ensure_ascii=False))
        np.savez_compressed(
            out / "bm25.npz",
            tf=self.bm25.tf.astype(np.float32),
            idf=self.bm25.idf,
            doc_len=self.bm25.doc_len,
        )
        (out / "bm25_vocab.json").write_text(json.dumps(self.bm25.vocab, ensure_ascii=False))
        np.savez_compressed(out / "lsa.npz", vocab_idf=self.idf, components=self.components,
                            dense=self.dense, vocab=json.dumps(self.vocab, ensure_ascii=False))

    @classmethod
    def load(cls, d: Path) -> "HybridIndex":
        repos = json.loads((d / "repos.json").read_text())
        z = np.load(d / "bm25.npz")
        vocab = json.loads((d / "bm25_vocab.json").read_text())
        bm25 = BM25(z["tf"].astype(np.float64), z["idf"], z["doc_len"], vocab)
        lz = np.load(d / "lsa.npz")
        return cls(repos, bm25, json.loads(str(lz["vocab"])), lz["vocab_idf"], lz["components"], lz["dense"])
