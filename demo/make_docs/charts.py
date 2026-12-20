"""Draws the two figures used by report.py (fig1.png, fig2.png) next to this script."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
q = ["Q1-23","Q2-23","Q3-23","Q4-23","Q1-24","Q2-24","Q3-24","Q4-24"]
v = [48.5,54.3,58.2,65.3,69.2,74.7,79.6,88.0]
f, a = plt.subplots(figsize=(6.4, 2.8), dpi=160)
a.bar(q, v, color=["#9fb8ad"]*4 + ["#1f6f5c"]*4, width=0.6)
for i, x in enumerate(v): a.text(i, x + 1.5, f"{x:.1f}", ha="center", fontsize=8)
a.set_ylabel("USD million"); a.set_title("Figure 1. Quarterly revenue, 2023–2024", loc="left", fontsize=10)
f.tight_layout(); f.savefig(os.path.join(HERE, "fig1.png"))
f, a = plt.subplots(figsize=(6.4, 2.6), dpi=160)
regs = ["North America", "Europe", "Asia-Pacific"]; y23 = [123.4, 58.9, 44.0]; y24 = [163.6, 75.3, 72.6]
import numpy as np; x = np.arange(3)
a.barh(x + 0.18, y23, 0.34, color="#c9d3cd", label="2023"); a.barh(x - 0.18, y24, 0.34, color="#1f6f5c", label="2024")
a.set_yticks(x, regs); a.invert_yaxis(); a.set_xlabel("USD million"); a.legend(frameon=False)
a.set_title("Figure 2. Revenue by region", loc="left", fontsize=10)
f.tight_layout(); f.savefig(os.path.join(HERE, "fig2.png"))
