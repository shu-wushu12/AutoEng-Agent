"""仅使用本机生成的缓存。文件由一行 JSON 元数据和 FAISS 二进制组成。"""

import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request

import faiss
import numpy as np

from autoeng_agent.exceptions import ModelResponseError
from autoeng_agent.llm.ollama import request_json
from autoeng_agent.semantic import PassageIndex, embed_batch
from autoeng_agent.vector_search import make_hit


def model_digest(settings):
    request = Request(f"http://127.0.0.1:{settings.port}/api/tags")
    result = request_json(request, settings.timeout)
    name = settings.embedding_model
    if ":" not in name:
        name += ":latest"
    for model in result.get("models", []):
        if model.get("name") == name and model.get("digest"):
            return model["digest"]
    raise ModelResponseError(f"未找到本地向量模型 {name}，请检查 ollama list")


def load_cache(path, key, count):
    if not path.is_file():
        return None
    try:
        header, data = path.read_bytes().split(b"\n", 1)
        meta = json.loads(header)
        if not isinstance(meta, dict) or meta.get("key") != key:
            return None
        if hashlib.sha256(data).hexdigest() != meta.get("checksum"):
            return None
        index = faiss.deserialize_index(np.frombuffer(data, dtype=np.uint8).copy())
        if (isinstance(index, faiss.IndexFlatIP) and index.ntotal == count
                and index.d == meta.get("dimension")):
            return index
    except (ValueError, RuntimeError):
        return None
    return None


def save_cache(path, key, index):
    data = faiss.serialize_index(index).tobytes()
    meta = {"key": key, "dimension": index.d, "checksum": hashlib.sha256(data).hexdigest()}
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件，成功关闭后再替换旧缓存。
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(meta).encode() + b"\n")
            stream.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class FaissIndex(PassageIndex):
    def __init__(self, cards, path, *, settings=None, rebuild=False):
        super().__init__(cards, settings=settings)
        path = Path(path)
        signature = [1, faiss.__version__, self.settings.embedding_model,
                     model_digest(self.settings), cards, self.texts]
        key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
        self.index = None if rebuild else load_cache(path, key, len(self.texts))
        self.cache_hit = self.index is not None
        if not self.cache_hit:
            matrix = embed_batch(self.texts, self.settings)
            self.index = faiss.IndexFlatIP(matrix.shape[1])
            self.index.add(np.ascontiguousarray(matrix, dtype=np.float32))
            save_cache(path, key, self.index)
        self.dimension = self.index.d

    def search_vector(self, card, query, k):
        rows = self.rows[card["part"]]
        count = rows.stop - rows.start
        if not count:
            return []
        selector = faiss.IDSelectorRange(rows.start, rows.stop)
        params = faiss.SearchParameters()
        params.sel = selector
        vector = np.ascontiguousarray(query[None, :], dtype=np.float32)
        # 多取一个，若第 k 名与下一名同分，取回该型号所有候选再按行号破同分。
        scores, ids = self.index.search(vector, min(k + 1, count), params=params)
        if k + 1 < count and scores[0, k - 1] == scores[0, k]:
            scores, ids = self.index.search(vector, count, params=params)
        order = np.lexsort((ids[0], -scores[0]))
        return [
            make_hit(card, self.texts[ids[0, i]], ids[0, i] - rows.start, scores[0, i])
            for i in order[:k] if ids[0, i] >= 0 and scores[0, i] > 0
        ]
