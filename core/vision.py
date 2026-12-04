"""Optional multimodal GGUF vision adapter (Stage 8).

Javes can describe screenshots and images with a local vision-language model
(LLaVA, Moondream, Qwen2-VL and similar) when one is configured. The adapter is
deliberately forgiving: if llama-cpp-python is missing, the model cannot be
loaded, or the installed llama.cpp build does not support the chat handler, it
returns ``None`` and the screen tools fall back to OCR.

Configuration (config.json)::

    "vision": {
      "model_path": "models/llm/moondream2-q4_k_m.gguf",
      "mmproj_path": "models/llm/moondream2-mmproj-f16.gguf",
      "context_size": 4096
    }
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Callable


class VisionModel:
    def __init__(self, model_path: Path, mmproj_path: Path | None = None,
                 context_size: int = 4096):
        self.model_path = Path(model_path)
        self.mmproj_path = Path(mmproj_path) if mmproj_path else None
        self.context_size = context_size
        self._llm = None

    def _load(self):
        if self._llm is not None:
            return self._llm
        from llama_cpp import Llama

        kwargs = {
            "model_path": str(self.model_path),
            "n_ctx": self.context_size,
            "verbose": False,
        }
        if self.mmproj_path is not None:
            # 0.3.x exposes chat handlers; older builds accept mmproj directly.
            try:
                from llama_cpp.llama_chat_format import Llava15ChatHandler

                kwargs["chat_handler"] = Llava15ChatHandler(
                    clip_model_path=str(self.mmproj_path))
            except Exception:
                kwargs["mmproj"] = str(self.mmproj_path)
        self._llm = Llama(**kwargs)
        return self._llm

    def describe(self, image_path: str | Path, question: str = "Describe this image.") -> str:
        llm = self._load()
        path = Path(image_path)
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": question},
                {"type": "image_url",
                 "image_url": {"url": f"data:{mime};base64,{encoded}"}},
            ],
        }]
        result = llm.create_chat_completion(messages=messages, max_tokens=500)
        return (result["choices"][0]["message"]["content"] or "").strip()


def build_describer(cfg) -> Callable[[str, str], str] | None:
    """Build a ``describe(image_path, question)`` callable from config, if usable."""
    model_path = cfg.abspath(cfg.get("vision.model_path", "") or "")
    if not model_path.is_file():
        return None
    mmproj_raw = cfg.get("vision.mmproj_path", "") or ""
    mmproj = cfg.abspath(mmproj_raw) if mmproj_raw else None
    if mmproj is not None and not mmproj.is_file():
        return None
    try:
        import llama_cpp  # noqa: F401
    except Exception:
        return None
    model = VisionModel(model_path, mmproj, int(cfg.get("vision.context_size", 4096)))
    try:
        model._load()
    except Exception:
        return None
    return model.describe
