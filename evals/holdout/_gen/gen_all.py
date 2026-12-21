"""Writes evals/holdout/projects/<project>/vN.xml."""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import compressor
from plcx import write

PROJECTS = {"compressor": (compressor, 4)}
try:
    import boiler

    PROJECTS["boiler"] = (boiler, 4)
except ImportError:
    pass
try:
    import mixer

    PROJECTS["mixer"] = (mixer, 5)
except ImportError:
    pass
root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "projects")
for name, (mod, n) in PROJECTS.items():
    for v in range(1, n + 1):
        write(os.path.join(root, name, f"v{v}.xml"), mod.build(v))
print("ok")
