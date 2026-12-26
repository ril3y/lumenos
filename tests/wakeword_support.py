"""Shared helpers for the lumenos-wakeword tests (not a test module)."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SERVICE = REPO / 'services/lumenos-wakeword'
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))

try:
    import numpy as np  # noqa: F401
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False

# Training tree on zeus with the models and the synthetic validation clips.
WAKEWORD_ROOT = Path(os.environ.get('LUMENOS_WAKEWORD_ROOT', '/fast-pool/projects/lumenos-wakeword'))
# The locked onnxruntime wheel (build/locks/wakeword-runtime.json), fetched with
# image/prepare-wakeword.py --fetch-runtime DIR. Staging tests skip without it, like the models.
WAKEWORD_RUNTIME = Path(os.environ.get('LUMENOS_WAKEWORD_RUNTIME', Path.home() / '.cache/lumenos/wakeword-runtime'))
HAVE_RUNTIME = any(WAKEWORD_RUNTIME.glob('onnxruntime-*.whl')) if WAKEWORD_RUNTIME.is_dir() else False


def load_tool(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))    # also for extension-less tools
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stage_models(target):
    """Copy the locked models into target/ (hash-checked by prepare-wakeword), or None."""
    lock = json.loads((SERVICE / 'models.lock.json').read_text())
    if not (WAKEWORD_ROOT / lock['wakeword_models']['hey_lumen']['onnx']['source']).is_file():
        return None
    prep = load_tool('prepare_wakeword', REPO / 'image/prepare-wakeword.py')
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for filename, entry in prep.model_plan(lock, ('onnx', 'tflite')).items():
        shutil.copyfile(WAKEWORD_ROOT / entry['source'], target / filename)
    shutil.copyfile(SERVICE / 'models.lock.json', target / 'models.lock.json')
    return target
