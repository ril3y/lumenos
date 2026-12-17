"""Run the component's ordinary-metadata tests through repository discovery."""
import importlib.util
from pathlib import Path
p = Path(__file__).resolve().parents[1] / 'gc520-runtime/tests/drm_nodes.py'
spec = importlib.util.spec_from_file_location('gc520_drm_nodes_tests', p)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
DrmNodes = module.DrmNodes
