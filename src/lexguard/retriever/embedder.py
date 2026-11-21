"""임베딩 모델 추상화. 실제 모델은 선택 의존성(semantic extra)이라 지연 로드한다."""

import math
import os
import zlib
from typing import Protocol

from lexguard.config import PROJECT_ROOT

MODEL_NAME = "BAAI/bge-m3"


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    """로컬 다국어 임베딩 모델(bge-m3). 모델 캐시는 data/models에 둔다."""

    def __init__(self, model_name: str = MODEL_NAME):
        self.name = model_name
        self._model = None

    def _load(self):
        if self._model is None:
            # C: 드라이브 용량을 아끼려고 HF 캐시를 프로젝트 안으로 돌린다 (import 전에 설정해야 함)
            home = PROJECT_ROOT / "data" / "models"
            os.environ.setdefault("HF_HOME", str(home))
            cached = home / "hub" / f"models--{self.name.replace('/', '--')}"
            if cached.exists():  # 이미 받은 모델이면 HF Hub 네트워크 확인을 생략한다
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.name, device="cpu")
            self._model.max_seq_length = 512
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._load().encode(
            texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False
        )
        return vectors.tolist()


class HashEmbedder:
    """테스트용 결정적 임베더: 글자 3-gram을 해시해 정규화한 벡터. 모델이 필요 없다."""

    def __init__(self, dim: int = 256):
        self.name = f"hash-{dim}"
        self._dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self._dim
            compact = text.replace(" ", "")
            for i in range(max(len(compact) - 2, 1)):
                vec[zlib.crc32(compact[i : i + 3].encode("utf-8")) % self._dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out
