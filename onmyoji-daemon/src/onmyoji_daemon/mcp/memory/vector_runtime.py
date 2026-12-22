"""Preparação explícita e execução local do codificador multilíngue da memória."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import hashlib
from importlib import invalidate_caches
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from urllib.request import urlopen

from ...config_publication import write_instance_text
from ...state_layout import managed_state_path
from ..artifacts import reject_links


DIMENSIONS = 384
MODEL = "multilingual-e5-small-quantized-v1"
SOURCE = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/main/"
FILES = {
    "model.onnx": ("onnx/model_quantized.onnx", 118308185, "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
    "tokenizer.json": ("tokenizer.json", 17082730, "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
}
REQUIREMENTS = ("sqlite-vec==0.1.6", "tokenizers==0.22.1", "onnxruntime>=1.21,<2", "numpy>=1.26,<3")
_LOAD = threading.Lock()


class VectorError(RuntimeError):
    """Falha na camada opcional. A leitura lexical continua disponível."""


def directory(root):
    return managed_state_path(root, "mcp", "memory", "encoder")


def _check_file(path):
    reject_links(path)
    _, size, checksum = FILES[path.name]
    if path.stat().st_size != size:
        raise VectorError("Tamanho inesperado de um arquivo do modelo.")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != checksum:
        raise VectorError("O conteúdo do modelo não corresponde à versão validada.")


def _download(target):
    remote, size, _ = FILES[target.name]
    remaining = size
    with urlopen(SOURCE + remote, timeout=90) as response, target.open("xb") as file:
        if not response.geturl().startswith("https://"):
            raise VectorError("O download do modelo requer HTTPS.")
        while block := response.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(block)
            if remaining < 0:
                raise VectorError("O download excedeu o tamanho esperado.")
            file.write(block)
    _check_file(target)


def _extension(bundle):
    suffix = ".dll" if os.name == "nt" else ".dylib" if sys.platform == "darwin" else ".so"
    return bundle / "packages" / "sqlite_vec" / ("vec0" + suffix)


def installed(root):
    try:
        marker = directory(root) / "installed.json"
        reject_links(marker)
        if not marker.is_file() or marker.stat().st_size > 1024:
            return None
        record = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(record, dict) or record.get("model") != MODEL:
            return None
        release = record.get("release")
        if not isinstance(release, str) or not re.fullmatch("bundle-[a-f0-9]{16}", release):
            return None
        bundle = marker.parent / release
        extension = _extension(bundle)
        reject_links(extension)
        if not extension.is_file():
            return None
        for name, (_, size, _) in FILES.items():
            candidate = bundle / "models" / name
            reject_links(candidate)
            if not candidate.is_file() or candidate.stat().st_size != size:
                return None
        return bundle
    except (OSError, ValueError, RuntimeError):
        return None


class Encoder:
    """Uma sessão de CPU por instalação. A inferência recebe apenas textos locais."""
    def __init__(self, bundle):
        for name in FILES:
            _check_file(bundle / "models" / name)
        packages = bundle / "packages"
        reject_links(packages)
        if not packages.is_dir():
            raise VectorError("Componentes locais ausentes.")
        # O diretório é uma distribuição privada preparada e testada pelo setup.
        # Não publica as dependências opcionais no Python da máquina.
        location = str(packages)
        if location not in sys.path:
            sys.path.append(location)
            invalidate_caches()
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        self.np = numpy
        self.lock = threading.Lock()
        self.tokenizer = Tokenizer.from_file(str(bundle / "models" / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.model = onnxruntime.InferenceSession(str(bundle / "models" / "model.onnx"), options,
                                                   providers=["CPUExecutionProvider"])
        self.inputs = [field.name for field in self.model.get_inputs()]
        self.extension = _extension(bundle)
        reject_links(self.extension)
        with closing(sqlite3.connect(":memory:")) as check:
            self.attach(check)
            check.execute("SELECT vec_version()").fetchone()

    def attach(self, db):
        reject_links(self.extension)
        db.enable_load_extension(True)
        try:
            db.load_extension(str(self.extension))
        finally:
            db.enable_load_extension(False)

    def encode(self, text):
        np = self.np
        with self.lock:
            item = self.tokenizer.encode(text)
            data = {"input_ids": [item.ids], "attention_mask": [item.attention_mask],
                    "token_type_ids": [item.type_ids]}
            feeds = {name: np.asarray(data[name], dtype=np.int64) for name in self.inputs}
            hidden = self.model.run(None, feeds)[0][0]
            vector = hidden[np.asarray(item.attention_mask, dtype=bool)].mean(axis=0)
            norm = np.linalg.norm(vector)
            if vector.shape != (DIMENSIONS,) or not np.isfinite(norm) or norm <= 0:
                raise VectorError("Vetor de dimensão ou norma inválida.")
            return (vector / norm).astype("<f4").tobytes()


@lru_cache(maxsize=1)
def _encoder(bundle):
    return Encoder(bundle)


def encoder(root):
    bundle = installed(root)
    if bundle is None:
        raise VectorError("Prepare o modelo no painel Web em MCP → Memória → Configurações.")
    with _LOAD:
        return _encoder(bundle)


def install(root, announce):
    """Baixa, valida e testa antes da publicação. Uma falha conserva a instalação anterior."""
    from ...management import pip_invocation
    from ..runtime import mcp_runtime_python

    root = root.resolve()
    executable = mcp_runtime_python(root)
    target = directory(root)
    scratch = root / "tmp" / "memory-install"
    reject_links(scratch)
    reject_links(target)
    scratch.mkdir(parents=True, exist_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="prepare-", dir=scratch) as stage:
        bundle = Path(stage) / "bundle"
        models = bundle / "models"
        models.mkdir(parents=True)
        env = {key: value for key, value in os.environ.items() if key.upper() not in {
            "PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PIP_TARGET", "PIP_PREFIX", "PIP_USER"}}
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", TEMP=stage, TMP=stage, TMPDIR=stage)
        announce("Preparando o ONNX Runtime, o tokenizador e a extensão SQLite...")
        command = pip_invocation(executable, ["install", "--disable-pip-version-check", "--no-input",
            "--no-cache-dir", "--no-compile", "--only-binary=:all:", "--target", str(bundle / "packages"), *REQUIREMENTS])
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(command, check=True, capture_output=True, cwd=stage, env=env, timeout=900, creationflags=flags)
        announce("Baixando e verificando o modelo multilíngue...")
        for name in FILES:
            _download(models / name)
        announce("Testando a geração e a consulta de vetores...")
        source = Path(__file__).resolve().parents[3]
        probe = """import sqlite3, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from onmyoji_daemon.mcp.memory.vector_runtime import Encoder
model = Encoder(Path(sys.argv[2]))
value = model.encode('query: revisão de pedidos')
db = sqlite3.connect(':memory:')
model.attach(db)
distance = db.execute('SELECT vec_distance_cosine(?,?)', (value, value)).fetchone()[0]
if distance is None or abs(distance) > 0.0001:
    raise ValueError('Distância inválida')
"""
        subprocess.run([str(executable), "-B", "-I", "-c", probe, str(source), str(bundle)], check=True,
                       capture_output=True, cwd=stage, env=env, timeout=120, creationflags=flags)
        release = "bundle-" + secrets.token_hex(8)
        bundle.rename(target / release)
        write_instance_text(root, target / "installed.json", json.dumps({"model": MODEL, "release": release}))
