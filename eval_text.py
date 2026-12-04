"""无仓库名时的语义检索评测：人工标注的小样本查询集。

只用于看趋势（12 条），不当作严谨 benchmark。
"""
from __future__ import annotations

from pathlib import Path

from repodedup.index import HybridIndex

DATA = Path(__file__).resolve().parent / "data"

# (查询, 期望出现在 top-k 的仓库关键词片段)
CASES = [
    ("spatial transcriptomics deconvolution",
     ["graphst", "deepst", "spatialprompt", "nlsdeconv", "cell2location", "stereoscope", "spotlight"]),
    ("single cell RNA integration",
     ["scanpy", "harmony", "scvi", "seurat", "single-cell-best-practices", "bbknn", "scran"]),
    ("cryoEM particle picking",
     ["warp", "cryosparc", "topaz", "cryolo", "relion", "eman"]),
    ("molecular docking scoring",
     ["vina", "smina", "diffdock", "gnina", "docking", "autodock"]),
    ("phylogenetic tree inference",
     ["iqtree", "raxml", "fasttree", "tree", "phylo", "beast"]),
    ("proteomics peptide quantification",
     ["msfragger", "diann", "openms", "pyopenms", "proteomics", "spectrum"]),
    ("variant calling pipeline",
     ["gatk", "bcftools", "freebayes", "deepvariant", "clair", "snippy", "dysgu", "raredisease", "viralrecon"]),
    ("genome assembly long reads",
     ["hifiasm", "flye", "spades", "canu", "assembly", "assembler"]),
    ("metagenomics taxonomic profiling",
     ["kraken", "metaphlan", "sourmash", "humann", "taxonom", "metagenom"]),
    ("molecular dynamics simulation",
     ["gromacs", "openmm", "lammps", "mdanalysis", "mcmd", "gpumd", "atomify", "uammd", "dynamics"]),
    ("microbiome differential abundance",
     ["deseq2", "edger", "ancom", "maaslin", "microbiome", "abundance"]),
    ("medical image segmentation",
     ["nnunet", "monai", "deepslide", "torchseg", "segmentation", "病理", "histolog"]),
]


def main() -> None:
    idx = HybridIndex.load(DATA / "hybrid")
    if not any(r.get("description") for r in idx.repos):
        print("⚠ 语料里没有仓库描述（description）——语义查询基本召不回，先跑 enrich.py 再评。\n")
    modes = ["lexical", "dense", "hybrid"]
    print(f"{'query':<40}" + "".join(f"{m:>9}" for m in modes))
    print("-" * 67)
    acc = {m: 0 for m in modes}
    for q, keys in CASES:
        row = f"{q:<40}"
        for m in modes:
            got = [r["repo"].lower() for r in idx.search(q, k=5, mode=m)]
            hit = any(any(k in g for k in keys) for g in got)
            acc[m] += hit
            row += f"{'hit' if hit else '-':>9}"
        print(row)
    print("-" * 67)
    n = len(CASES)
    print(f"{'含期望仓库的查询占比':<36}" + "".join(f"{acc[m] / n:>9.2f}" for m in modes))


if __name__ == "__main__":
    main()
