import json, sys, subprocess, os
d = sys.argv[1]; out = sys.argv[2]
j = json.load(open(f"{d}/frames.json")); fr = j["frames"]; marks = j["marks"]
end = marks[-1]["t"] + 1.5
def speed(t):
    s = 1
    for m in marks:
        if m["t"] <= t: s = m["speed"]
    return s
lines = []; total = 0
for i, f in enumerate(fr):
    t1 = fr[i + 1]["t"] if i + 1 < len(fr) else end
    dur = max(0.0, t1 - f["t"]) / speed(f["t"])
    if dur <= 0: continue
    lines += [f"file '{os.path.abspath(f['f'])}'", f"duration {dur:.4f}"]; total += dur
lines.append(f"file '{os.path.abspath(fr[-1]['f'])}'")
open(f"{d}/list.txt", "w").write("\n".join(lines))
print("output seconds", round(total, 1))
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{d}/list.txt",
                "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart", out], check=True)
