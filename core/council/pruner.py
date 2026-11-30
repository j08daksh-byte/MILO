"""
MILO Core Council — Context Pruner for Efficient Escalation & Dialectic Deliberation.

Extracts essential task context (objective, constraints, diffs, test logs)
while eliminating conversation noise, applying explicit budgets, recording
pruning telemetry, and strictly preserving founder instructions and safety rules.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("milo.council.pruner")


class ContextOverflowError(Exception):
    """Raised when mandatory context (objective, constraints, safety invariants) exceeds hard budget."""
    pass


def escape_framing(text: str) -> str:
    """Neutralize delimiter breakout attempts within untrusted text."""
    if not text:
        return ""
    tag_pattern = re.compile(
        r"<\s*(/)?\s*(council_briefing|objective|founder_mandates|security_invariants|project_state|architectural_decisions|codebase_gaps|source_excerpts|code_diff|test_results|role_instruction|proposed_solution_under_review|your_initial_proposal|challenger_critique)\b([^>]*)>",
        re.IGNORECASE,
    )
    return tag_pattern.sub(lambda m: f"&lt;{m.group(1) or ''}{m.group(2)}{m.group(3)}&gt;", text)


@dataclass
class PruningReport:
    """Detailed audit metrics of context pruning."""
    original_chars: int = 0
    pruned_chars: int = 0
    char_budget: int = 0
    estimated_tokens: int = 0
    retained_sections: List[str] = field(default_factory=list)
    removed_sections: List[str] = field(default_factory=list)
    truncated_sections: Dict[str, str] = field(default_factory=dict)
    mandatory_preserved: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "original_chars": self.original_chars,
            "pruned_chars": self.pruned_chars,
            "char_budget": self.char_budget,
            "estimated_tokens": self.estimated_tokens,
            "retained_sections": self.retained_sections,
            "removed_sections": self.removed_sections,
            "truncated_sections": self.truncated_sections,
            "mandatory_preserved": self.mandatory_preserved,
        }


class ContextPruner:
    """
    Prunes execution context to eliminate token bloat when escalating
    tasks to Tier 2/3 models, preserving critical mandates and evidence.
    """

    DEFAULT_MAX_BRIEFING_CHARS = 12000  # ~3,000 tokens
    DEFAULT_MAX_TURN_CHARS = 16000      # ~4,000 tokens per dialectic turn
    DEFAULT_MAX_DIFF_LINES = 200
    DEFAULT_MAX_LOG_LINES = 100
    DEFAULT_MAX_SOURCE_CHARS = 4000
    DEFAULT_MAX_DECISIONS = 3
    DEFAULT_MAX_GAPS = 3

    DEFAULT_SECURITY_INVARIANTS = [
        "Free-First: $0.00 unapproved spend limit; all paid spend requires founder approval.",
        "Anti-Reset: Zero git reset --hard, git clean, or git stash.",
        "Workspace Confinement: Operations strictly confined to active workspace.",
        "Empirical Verification: Passing automated tests outrank model consensus.",
        "Zero Plaintext Secrets: Never log or persist API tokens, keys, or credentials.",
    ]

    @classmethod
    def prune_context(
        cls,
        objective: str,
        founder_instructions: Optional[List[str]] = None,
        security_invariants: Optional[List[str]] = None,
        source_excerpts: Optional[Dict[str, str]] = None,
        code_diff: Optional[str] = None,
        test_results: Optional[str] = None,
        max_source_chars: int = DEFAULT_MAX_SOURCE_CHARS,
    ) -> str:
        """
        Backward-compatible wrapper for assemble_briefing.
        Returns raw pruned string.
        """
        briefing, _ = cls.assemble_briefing(
            objective=objective,
            founder_instructions=founder_instructions,
            security_invariants=security_invariants,
            source_excerpts=source_excerpts,
            code_diff=code_diff,
            test_results=test_results,
            max_source_chars=max_source_chars,
        )
        return briefing

    @classmethod
    def assemble_briefing(
        cls,
        objective: str,
        founder_instructions: Optional[List[str]] = None,
        security_invariants: Optional[List[str]] = None,
        project_state: Optional[Dict[str, Any]] = None,
        architectural_decisions: Optional[List[Dict[str, str]]] = None,
        codebase_gaps: Optional[List[str]] = None,
        source_excerpts: Optional[Dict[str, str]] = None,
        code_diff: Optional[str] = None,
        test_results: Optional[str] = None,
        char_budget: int = DEFAULT_MAX_BRIEFING_CHARS,
        max_source_chars: int = DEFAULT_MAX_SOURCE_CHARS,
    ) -> Tuple[str, PruningReport]:
        """
        Assemble a pruned, token-bounded briefing payload.
        
        Strict Priority Hierarchy:
        1. Mandatory (Cannot drop): Objective, Founder Mandates, Security Invariants.
           If these alone exceed char_budget, raise ContextOverflowError.
        2. High Priority: Project State (milestone, queue) & Architectural Decisions.
        3. Medium Priority: Prioritized Codebase Gaps.
        4. Bounded Evidence: Source excerpts, code diffs.
        5. Supplementary: Test results / logs (tail only).
        """
        report = PruningReport(char_budget=char_budget)

        raw_components = [
            objective or "",
            "\n".join(founder_instructions or []),
            "\n".join(security_invariants or []),
            str(project_state or ""),
            str(architectural_decisions or ""),
            "\n".join(codebase_gaps or []),
            "".join((source_excerpts or {}).values()),
            code_diff or "",
            test_results or "",
        ]
        report.original_chars = sum(len(c) for c in raw_components)

        # -----------------------------------------------------------------------
        # 1. Mandatory Sections (Level 1)
        # -----------------------------------------------------------------------
        mandatory_blocks: List[str] = []

        # Clean objective
        clean_obj = escape_framing((objective or "").strip())
        if not clean_obj:
            raise ContextOverflowError("Objective cannot be empty.")
        obj_block = f"<objective>\n{clean_obj}\n</objective>"
        mandatory_blocks.append(obj_block)
        report.retained_sections.append("objective")

        # Founder Mandates
        instructions = list(founder_instructions or [])
        clean_inst = [escape_framing(inst.strip()) for inst in instructions if inst.strip()]
        if clean_inst:
            inst_body = "\n".join(f"- {inst}" for inst in clean_inst)
            inst_block = f"<founder_mandates>\n{inst_body}\n</founder_mandates>"
            mandatory_blocks.append(inst_block)
            report.retained_sections.append("founder_mandates")

        # Security Invariants
        invariants = list(cls.DEFAULT_SECURITY_INVARIANTS)
        if security_invariants:
            for inv in security_invariants:
                inv_clean = escape_framing(inv.strip())
                if inv_clean and inv_clean not in invariants:
                    invariants.append(inv_clean)
        inv_body = "\n".join(f"- {inv}" for inv in invariants)
        inv_block = f"<security_invariants>\n{inv_body}\n</security_invariants>"
        mandatory_blocks.append(inv_block)
        report.retained_sections.append("security_invariants")

        mandatory_text = "\n\n".join(mandatory_blocks)
        mandatory_len = len(mandatory_text)

        # Budget Check on Mandatory Context
        # Reserve at least 200 chars for briefing framing tags
        if mandatory_len > (char_budget - 200):
            report.mandatory_preserved = False
            raise ContextOverflowError(
                f"Mandatory context size ({mandatory_len} chars) exceeds available Council briefing budget "
                f"({char_budget - 200} chars). Cannot prune critical founder mandates or security invariants."
            )

        remaining_budget = char_budget - mandatory_len - 200

        # -----------------------------------------------------------------------
        # 2. Project State (Level 2)
        # -----------------------------------------------------------------------
        optional_blocks: List[str] = []

        if project_state and remaining_budget > 300:
            st_milestone = escape_framing(str(project_state.get("active_milestone", "Unknown")))
            st_status = escape_framing(str(project_state.get("milestone_status", "ACTIVE")))
            st_seq = escape_framing(str(project_state.get("state_sequence", 1)))
            st_queue = escape_framing(str(project_state.get("active_queue", "")))
            state_lines = [
                f"- Active Milestone: {st_milestone} ({st_status})",
                f"- State Sequence: {st_seq}",
            ]
            if st_queue:
                state_lines.append(f"- Active Queue: {st_queue}")
            state_body = "\n".join(state_lines)
            state_block = f"<project_state>\n{state_body}\n</project_state>"
            if len(state_block) <= remaining_budget:
                optional_blocks.append(state_block)
                report.retained_sections.append("project_state")
                remaining_budget -= len(state_block)
            else:
                report.removed_sections.append("project_state")

        # -----------------------------------------------------------------------
        # 3. Architectural Decisions (Level 2)
        # -----------------------------------------------------------------------
        if architectural_decisions and remaining_budget > 400:
            clean_decs: List[str] = []
            for dec in architectural_decisions[-cls.DEFAULT_MAX_DECISIONS:]:
                title = escape_framing(dec.get("title", ""))
                decision = escape_framing(dec.get("decision", ""))
                clean_decs.append(f"- {title}: {decision[:150]}")
            if clean_decs:
                dec_block = f"<architectural_decisions>\n" + "\n".join(clean_decs) + "\n</architectural_decisions>"
                if len(dec_block) <= remaining_budget:
                    optional_blocks.append(dec_block)
                    report.retained_sections.append("architectural_decisions")
                    remaining_budget -= len(dec_block)
                else:
                    report.removed_sections.append("architectural_decisions")

        # -----------------------------------------------------------------------
        # 4. Codebase Gaps (Level 3 - Deduplicated & Prioritized)
        # -----------------------------------------------------------------------
        if codebase_gaps and remaining_budget > 300:
            # Deduplicate while preserving order
            seen_gaps = set()
            unique_gaps = []
            for g in codebase_gaps:
                cg = escape_framing(g.strip())
                if cg and cg not in seen_gaps:
                    seen_gaps.add(cg)
                    unique_gaps.append(cg)

            selected_gaps = unique_gaps[: cls.DEFAULT_MAX_GAPS]
            if selected_gaps:
                gaps_block = f"<codebase_gaps>\n" + "\n".join(f"- {g[:150]}" for g in selected_gaps) + "\n</codebase_gaps>"
                if len(gaps_block) <= remaining_budget:
                    optional_blocks.append(gaps_block)
                    report.retained_sections.append("codebase_gaps")
                    remaining_budget -= len(gaps_block)
                else:
                    report.removed_sections.append("codebase_gaps")

        # -----------------------------------------------------------------------
        # 5. Source Excerpts (Level 4 - Strictly Bounded)
        # -----------------------------------------------------------------------
        if source_excerpts and remaining_budget > 500:
            excerpt_lines: List[str] = []
            allowed_source_chars = min(max_source_chars, remaining_budget - 200)
            chars_accumulated = 0
            for file_path, content in source_excerpts.items():
                clean_path = escape_framing(file_path)
                avail = allowed_source_chars - chars_accumulated
                if avail <= 0:
                    break
                snippet = content[:avail]
                chars_accumulated += len(snippet)
                excerpt_lines.append(f"--- File: {clean_path} ---\n{snippet}")
                if len(content) > avail or chars_accumulated >= allowed_source_chars:
                    excerpt_lines.append("[EXCERPTS TRUNCATED: REACHED MAX BOUND]")
                    report.truncated_sections["source_excerpts"] = f"Truncated to {chars_accumulated} chars"
                    break

            if excerpt_lines:
                src_block = f"<source_excerpts>\n" + escape_framing("\n".join(excerpt_lines)) + "\n</source_excerpts>"
                optional_blocks.append(src_block)
                report.retained_sections.append("source_excerpts")
                remaining_budget -= len(src_block)
        elif source_excerpts:
            report.removed_sections.append("source_excerpts")

        # -----------------------------------------------------------------------
        # 6. Code Diff (Level 4 - Bounded Lines)
        # -----------------------------------------------------------------------
        if code_diff and remaining_budget > 300:
            diff_lines = code_diff.strip().splitlines()
            if len(diff_lines) > cls.DEFAULT_MAX_DIFF_LINES:
                diff_lines = diff_lines[: cls.DEFAULT_MAX_DIFF_LINES]
                diff_lines.append(f"... [DIFF TRUNCATED: EXCEEDED {cls.DEFAULT_MAX_DIFF_LINES} LINES]")
                report.truncated_sections["code_diff"] = f"Truncated to {cls.DEFAULT_MAX_DIFF_LINES} lines"
            clean_diff = escape_framing("\n".join(diff_lines))
            diff_block = f"<code_diff>\n{clean_diff}\n</code_diff>"
            if len(diff_block) <= remaining_budget:
                optional_blocks.append(diff_block)
                report.retained_sections.append("code_diff")
                remaining_budget -= len(diff_block)
            else:
                report.removed_sections.append("code_diff")
        elif code_diff:
            report.removed_sections.append("code_diff")

        # -----------------------------------------------------------------------
        # 7. Test Results (Level 5 - Tail Lines Only)
        # -----------------------------------------------------------------------
        if test_results and remaining_budget > 200:
            log_lines = test_results.strip().splitlines()
            if len(log_lines) > cls.DEFAULT_MAX_LOG_LINES:
                log_lines = log_lines[-cls.DEFAULT_MAX_LOG_LINES :]
                log_lines.insert(0, f"... [LOGS TRUNCATED: SHOWING LAST {cls.DEFAULT_MAX_LOG_LINES} LINES]")
                report.truncated_sections["test_results"] = f"Truncated to last {cls.DEFAULT_MAX_LOG_LINES} lines"
            clean_logs = escape_framing("\n".join(log_lines))
            log_block = f"<test_results>\n{clean_logs}\n</test_results>"
            if len(log_block) <= remaining_budget:
                optional_blocks.append(log_block)
                report.retained_sections.append("test_results")
                remaining_budget -= len(log_block)
            else:
                report.removed_sections.append("test_results")
        elif test_results:
            report.removed_sections.append("test_results")

        # Assemble full briefing
        all_sections = ["<council_briefing>"] + mandatory_blocks + optional_blocks + ["</council_briefing>"]
        briefing_text = "\n\n".join(all_sections)

        report.pruned_chars = len(briefing_text)
        report.estimated_tokens = report.pruned_chars // 4

        logger.info(
            f"Council context pruned: original={report.original_chars}c -> pruned={report.pruned_chars}c "
            f"(~{report.estimated_tokens} tokens, budget={char_budget}c). "
            f"Retained: {report.retained_sections}, Removed: {report.removed_sections}"
        )
        return briefing_text, report

    @classmethod
    def prune_turn_payload(
        cls,
        base_briefing: str,
        role_instruction: str,
        prior_turns: Optional[Dict[str, str]] = None,
        max_turn_chars: int = DEFAULT_MAX_TURN_CHARS,
    ) -> Tuple[str, PruningReport]:
        """
        Prunes multi-turn dialectic payloads to prevent token explosion across debate rounds.
        Ensures Challenger critique and Proposer rebuttal fit within max_turn_chars.
        """
        report = PruningReport(char_budget=max_turn_chars)
        raw_size = len(base_briefing) + len(role_instruction)
        if prior_turns:
            raw_size += sum(len(v) for v in prior_turns.values())
        report.original_chars = raw_size

        role_block = f"<role_instruction>\n{role_instruction.strip()}\n</role_instruction>"
        fixed_len = len(base_briefing) + len(role_block) + 100

        if fixed_len > max_turn_chars:
            # Even base briefing + instruction is large; re-prune briefing or raise
            raise ContextOverflowError(
                f"Base briefing and role instruction ({fixed_len} chars) exceed turn budget ({max_turn_chars} chars)."
            )

        avail_for_turns = max_turn_chars - fixed_len
        turn_blocks: List[str] = []

        if prior_turns:
            num_turns = len(prior_turns)
            overhead_per_turn = 100  # for tags, warnings, and spacing
            usable_for_content = max(50, avail_for_turns - (num_turns * overhead_per_turn))
            per_turn_content_budget = usable_for_content // max(1, num_turns)

            for tag_name, content in prior_turns.items():
                clean_content = escape_framing(content.strip())
                if len(clean_content) > per_turn_content_budget:
                    clean_content = clean_content[:per_turn_content_budget] + f"\n... [CONTENT TRUNCATED TO {per_turn_content_budget} CHARS]"
                    report.truncated_sections[tag_name] = f"Truncated to {per_turn_content_budget} chars"
                turn_blocks.append(f"<{tag_name}>\n{clean_content}\n</{tag_name}>")
                report.retained_sections.append(tag_name)

        parts = [base_briefing] + turn_blocks + [role_block]
        final_prompt = "\n\n".join(parts)
        if len(final_prompt) > max_turn_chars:
            final_prompt = final_prompt[:max_turn_chars]
        report.pruned_chars = len(final_prompt)
        report.estimated_tokens = report.pruned_chars // 4

        return final_prompt, report
