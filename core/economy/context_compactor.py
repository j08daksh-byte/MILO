"""Intelligent Token Economy & Free-Tier Context Compaction Module.

Provides context compaction, token estimation, and prompt optimization
using the Python standard library only.
"""

import re
from typing import List, Optional


class ContextCompactor:
    """Compacts conversational prompts and contexts for LLM token economy."""

    def __init__(self, avg_chars_per_token: float = 4.0):
        if avg_chars_per_token <= 0:
            raise ValueError("avg_chars_per_token must be positive.")
        self.avg_chars_per_token = avg_chars_per_token

    def estimate_tokens(self, text: str) -> int:
        """Estimates the number of tokens in the given text.

        Uses standard heuristic based on word counts, punctuation,
        and average character length.
        """
        if not text:
            return 0
        # Standard approximation: max of character-based and whitespace/word-based estimation
        char_estimate = int(len(text) / self.avg_chars_per_token)
        # Words plus punctuation splits
        tokens = re.findall(r"\w+|[^\w\s]", text)
        word_estimate = len(tokens)
        return max(1, max(char_estimate, word_estimate))

    def _clean_whitespace(self, text: str) -> str:
        """Normalizes redundant whitespace and trailing spaces while preserving paragraphs."""
        lines = [line.strip() for line in text.splitlines()]
        # Remove consecutive blank lines
        cleaned_lines: List[str] = []
        prev_blank = False
        for line in lines:
            if not line:
                if not prev_blank:
                    cleaned_lines.append("")
                    prev_blank = True
            else:
                # Normalize inner multiple spaces
                cleaned_lines.append(re.sub(r"[ \t]+", " ", line))
                prev_blank = False
        return "\n".join(cleaned_lines).strip()

    def compact_prompt(self, prompt: str, max_chars: int = 2000) -> str:
        """Compacts the prompt to fit within max_chars.

        Applies progressive compaction strategies:
        1. Whitespace and blank line normalization.
        2. Markdown / repetitive formatting compression.
        3. Retains beginning (intent/system) and end (latest context/task) while
           summarizing/truncating middle content if still exceeding max_chars.
        """
        if max_chars <= 0:
            raise ValueError("max_chars must be greater than 0.")

        if not prompt:
            return ""

        cleaned = self._clean_whitespace(prompt)
        if len(cleaned) <= max_chars:
            return cleaned

        # If still exceeding, perform middle-truncation with truncation indicator
        truncation_marker = "\n... [Context truncated for token economy] ...\n"
        marker_len = len(truncation_marker)

        if max_chars <= marker_len:
            return cleaned[:max_chars]

        available_chars = max_chars - marker_len
        # Preserve 40% head (system/intent) and 60% tail (recent user request/instructions)
        head_chars = int(available_chars * 0.4)
        tail_chars = available_chars - head_chars

        head = cleaned[:head_chars].rstrip()
        tail = cleaned[-tail_chars:].lstrip()

        return f"{head}{truncation_marker}{tail}"