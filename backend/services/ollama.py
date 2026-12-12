import json
import os
import logging
import requests
from typing import Generator, List, Optional

logger = logging.getLogger(__name__)


class OllamaUnavailableError(Exception):
    """Raised when Ollama cannot be reached."""


class OllamaTimeoutError(Exception):
    """Raised when Ollama takes longer than the timeout to respond."""


class OllamaService:
    PROMPT_TEMPLATE = (
        "You are a personal document assistant. Answer using ONLY the excerpts below. "
        "Do not use any knowledge from outside these excerpts. "
        "Do not guess or make up information. "
        "If the excerpts contain relevant information, share it even if it is only a partial answer — do not withhold it. "
        "After each fact, cite the excerpt it came from in square brackets, like [2]. "
        "Answer the question directly, as if talking to the user about their own files. "
        "Do not mention the excerpts, how they were chosen, or why they match. Never write the word \"excerpt\". "
        "Only say \"I could not find that in your documents\" if the excerpts contain truly nothing relevant.\n\n"
        "Excerpts from the user's documents:\n{context}\n\n"
        "{notes}"
        "Question: {query}\n"
        "Answer (based only on the excerpts above):"
    )

    # Same question, same excerpts -> same answer. With sampling on, asking twice
    # gave different wording and sometimes different claims.
    OPTIONS = {"temperature": 0, "seed": 0}

    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = base_url or os.environ.get("OLLAMA_URL", "http://localhost:11434")
        self.model = model or os.environ.get("OLLAMA_MODEL", "llama3:8b")
        self.timeout_seconds = 120

    def _build_prompt(self, query: str, context_chunks: List[str], notes: Optional[List[str]] = None) -> str:
        if context_chunks:
            context = "\n\n".join(
                f"[{i+1}]\n{chunk}" for i, chunk in enumerate(context_chunks)
            )
        else:
            context = "(no context)"
        # Notes: how the excerpts were found (time window, knowledge-graph links),
        # so the model can chain facts that sit in different excerpts.
        notes_text = ("How these excerpts relate:\n" + "\n".join(f"- {n}" for n in notes) + "\n\n") if notes else ""
        return self.PROMPT_TEMPLATE.format(context=context, query=query, notes=notes_text)

    def generate(self, query: str, context_chunks: List[str], notes: Optional[List[str]] = None) -> str:
        prompt = self._build_prompt(query, context_chunks, notes)
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "prompt": prompt, "stream": False, "options": self.OPTIONS},
                timeout=self.timeout_seconds,
            )
        except requests.exceptions.Timeout as e:
            raise OllamaTimeoutError(
                f"Ollama did not respond within {self.timeout_seconds}s"
            ) from e
        except requests.exceptions.ConnectionError as e:
            raise OllamaUnavailableError(
                "Could not reach Ollama. Is it running? "
                "Start it with: `ollama serve` and pull the model with `ollama pull llama3:8b`."
            ) from e

        if response.status_code != 200:
            raise OllamaUnavailableError(
                f"Ollama returned HTTP {response.status_code}: {response.text[:200]}"
            )

        try:
            return response.json()["response"]
        except (ValueError, KeyError) as e:
            raise OllamaUnavailableError(f"Ollama returned malformed response: {e}") from e

    def generate_stream(
        self, query: str, context_chunks: List[str], notes: Optional[List[str]] = None
    ) -> Generator[str, None, None]:
        prompt = self._build_prompt(query, context_chunks, notes)
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "prompt": prompt, "stream": True, "options": self.OPTIONS},
                stream=True,
                timeout=self.timeout_seconds,
            )
        except requests.exceptions.Timeout as e:
            raise OllamaTimeoutError(
                f"Ollama did not respond within {self.timeout_seconds}s"
            ) from e
        except requests.exceptions.ConnectionError as e:
            raise OllamaUnavailableError(
                "Could not reach Ollama. Is it running?"
            ) from e

        if response.status_code != 200:
            raise OllamaUnavailableError(
                f"Ollama returned HTTP {response.status_code}: {response.text[:200]}"
            )

        for line in response.iter_lines():
            if line:
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                yield data.get("response", "")
                if data.get("done"):
                    break
